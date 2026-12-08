using System;
using System.Collections.Generic;
using System.Globalization;
using System.IO;
using System.Linq;
using System.Text.Json;

namespace XIVgate.RevitBridge;

// Immutable, content-verified local acceleration. No Autodesk dependency.
public static class PreparedModelCache
{
    const string Package = "xivgate_revit_bridge";
    const string RootMarker = ".agr_revit_bridge_prepared_root.json";
    const string ReadyMarker = ".agr_revit_bridge_prepared.json";
    const int MaximumDescriptorBytes = 8 * 1024 * 1024;
    public sealed class Entry
    {
        public string SourceSha256 { get; internal set; } = "";
        public string CreatedUtc { get; internal set; } = "";
        public string ModelPath { get; internal set; } = "";
        public string SourceFormat { get; internal set; } = "";
        public string[] Warnings { get; internal set; } = Array.Empty<string>();
        public JsonElement[] WarningRecords { get; internal set; } = Array.Empty<JsonElement>();
        public string ModelSha256 { get; internal set; } = "";
        public long ModelBytes { get; internal set; }
        public string Directory { get; internal set; } = "";
        public JsonElement[] Dependencies { get; internal set; } = Array.Empty<JsonElement>();
    }
    public static Entry? TryGet(string jobRoot, string sourceSha, string revitYear, string revitBuild, bool ignoreSourceChanges = false, string sourceIdentity = "")
    {
        ValidateKey(sourceSha, revitYear, revitBuild);
        string root = CacheRoot(jobRoot);
        if (!System.IO.Directory.Exists(root)) {
            if (File.Exists(root)) throw new IOException("Prepared cache path is a file.");
            return null;
        }
        ValidateRoot(root);
        foreach (string directory in System.IO.Directory.GetDirectories(root).OrderByDescending(System.IO.Directory.GetLastWriteTimeUtc)) {
            try {
                string id = Path.GetFileName(directory);
                if (!Guid.TryParseExact(id, "N", out _) || id != id.ToLowerInvariant()) continue;
                Protocol.Below(root, directory);
                string ready = Protocol.Below(root, Path.Combine(directory, ReadyMarker));
                if (!File.Exists(ready)) continue; // A crashed publisher never exposes its partial copy.
                using var document = ReadBounded(ready);
                var value = document.RootElement;
                if (!Identity(value, "prepared_model") || (!Integer(value, "policy", 1) && !Integer(value, "policy", 2)) ||
                    Protocol.String(value, "entry_id") != id || !IsHash(Protocol.String(value, "source_sha256")) ||
                    (!ignoreSourceChanges && Protocol.String(value, "source_sha256") != sourceSha) ||
                    Protocol.String(value, "revit_version") != revitYear || Protocol.String(value, "revit_build") != revitBuild ||
                    Protocol.String(value, "model_file") != "model.rvt") continue;
                if (!ReadyDescriptor(value, id) || (sourceIdentity.Length > 0 && Protocol.String(value, "source_identity") != sourceIdentity)) continue;
                string hash = Protocol.String(value, "model_sha256"), format = Protocol.String(value, "source_format");
                if (!IsHash(hash) || (ignoreSourceChanges && Protocol.String(value, "source_sha256") != sourceSha && hash != sourceSha
                    && (string.IsNullOrEmpty(sourceIdentity) || Protocol.String(value, "source_identity") != sourceIdentity)) || string.IsNullOrWhiteSpace(format) ||
                    !value.TryGetProperty("model_bytes", out var bytes) || !bytes.TryGetInt64(out long length) || length <= 0 ||
                    !DateTimeOffset.TryParseExact(Protocol.String(value, "created_utc"), "O", CultureInfo.InvariantCulture, DateTimeStyles.None, out _) ||
                    !value.TryGetProperty("warnings", out var warnings) || warnings.ValueKind != JsonValueKind.Array || warnings.EnumerateArray().Any(x => x.ValueKind != JsonValueKind.String) ||
                    !value.TryGetProperty("warning_records", out var records) || records.ValueKind != JsonValueKind.Array || records.EnumerateArray().Any(x => x.ValueKind != JsonValueKind.Object)) continue;
                bool hasDependencies = value.TryGetProperty("dependencies", out var dependencies);
                if (Integer(value, "policy", 2) && (!hasDependencies || dependencies.ValueKind != JsonValueKind.Array || dependencies.GetArrayLength() == 0)) continue;
                if (hasDependencies && !PreparedDependency.Matches(dependencies)) return null;
                var contents = System.IO.Directory.GetFileSystemEntries(directory);
                if (contents.Length != 2 || contents.Any(x => Path.GetFileName(x) != "model.rvt" && Path.GetFileName(x) != ReadyMarker)) continue;
                string model = Protocol.Below(root, Path.Combine(directory, "model.rvt"));
                using (var input = new FileStream(model, FileMode.Open, FileAccess.Read, FileShare.Read))
                    if (input.Length != length || Compat.Hex(Compat.Sha256(input)).ToLowerInvariant() != hash) continue;
                return new Entry { SourceSha256 = Protocol.String(value, "source_sha256"), CreatedUtc = Protocol.String(value, "created_utc"), Directory = directory, ModelPath = model, SourceFormat = format, ModelSha256 = hash, ModelBytes = length,
                    Warnings = warnings.EnumerateArray().Select(x => x.GetString()!).ToArray(), WarningRecords = records.EnumerateArray().Select(x => x.Clone()).ToArray(), Dependencies = hasDependencies ? dependencies.EnumerateArray().Select(x => x.Clone()).ToArray() : Array.Empty<JsonElement>() };
            } catch (Exception ex) when (ex is IOException || ex is JsonException || ex is InvalidDataException || ex is UnauthorizedAccessException || ex is InvalidOperationException) {
                // Never repair or delete an untrusted/corrupt entry. Another immutable entry may be usable.
            }
        }
        return null;
    }
    public static Entry Publish(string jobRoot, string preparedPath, string sourceSha, string sourceFormat, string revitYear, string revitBuild,
        IEnumerable<string> warnings, IEnumerable<object> warningRecords, bool replaceExisting = false, string sourceIdentity = "", IEnumerable<PreparedDependency>? dependencies = null, bool dependenciesVerified = true)
    {
        string root = CacheRoot(jobRoot), key;
        using (var bytes = new MemoryStream(System.Text.Encoding.UTF8.GetBytes(root.ToUpperInvariant()))) key = Compat.Hex(Compat.Sha256(bytes));
        using var mutex = new System.Threading.Mutex(false, "Local\\XIVgate.RBB.Prepared." + key);
        bool held = false;
        try {
            try { held = mutex.WaitOne(TimeSpan.FromSeconds(30)); }
            catch (System.Threading.AbandonedMutexException) { held = true; }
            if (!held) throw new IOException("Prepared cache is being saved by another process.");
            return PublishLocked(jobRoot, preparedPath, sourceSha, sourceFormat, revitYear, revitBuild, warnings, warningRecords, replaceExisting, sourceIdentity, dependencies, dependenciesVerified);
        } finally { if (held) mutex.ReleaseMutex(); }
    }
    static Entry PublishLocked(string jobRoot, string preparedPath, string sourceSha, string sourceFormat, string revitYear, string revitBuild,
        IEnumerable<string> warnings, IEnumerable<object> warningRecords, bool replaceExisting = false, string sourceIdentity = "", IEnumerable<PreparedDependency>? dependencies = null, bool dependenciesVerified = true)
    {
        ValidateKey(sourceSha, revitYear, revitBuild);
        string root = CacheRoot(jobRoot);
        string prepared = Protocol.Below(Path.Combine(Path.GetFullPath(jobRoot), "input"), preparedPath);
        if (!string.Equals(Path.GetExtension(prepared), ".rvt", StringComparison.OrdinalIgnoreCase) || string.IsNullOrWhiteSpace(sourceFormat))
            throw new InvalidDataException("Only an owned prepared RVT copy can be cached.");
        // Validate even on a hit: callers cannot publish a foreign input by supplying a known hash.
        using (var input = new FileStream(prepared, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
            if (input.Length <= 0) throw new InvalidDataException("Empty prepared model.");
        var dependencyArray = (dependencies ?? Array.Empty<PreparedDependency>()).GroupBy(item => item.Path, StringComparer.OrdinalIgnoreCase).Select(group => group.First()).ToArray();
        if (dependencyArray.Length > 256) {
            if (dependenciesVerified) throw new IOException("Too many dependencies for prepared cache.");
            dependencyArray = dependencyArray.Take(256).ToArray();
        }
        using (var dependencyCheck = JsonDocument.Parse(JsonSerializer.Serialize(dependencyArray.Select(item => item.Descriptor()).ToArray())))
            if (dependenciesVerified && !PreparedDependency.Matches(dependencyCheck.RootElement)) throw new IOException("Dependencies changed during prepared cache publication.");
        var warningArray = warnings.ToArray();
        var recordArray = warningRecords.ToArray();
        if (warningArray.Any(x => x == null)) throw new InvalidDataException("Invalid warning text.");
        using (var records = JsonDocument.Parse(JsonSerializer.Serialize(recordArray)))
            if (records.RootElement.EnumerateArray().Any(x => x.ValueKind != JsonValueKind.Object)) throw new InvalidDataException("Invalid warning record.");
        if (!System.IO.Directory.Exists(root)) System.IO.Directory.CreateDirectory(root);
        NoLinks(root);
        if (!File.Exists(Path.Combine(root, RootMarker))) {
            if (System.IO.Directory.EnumerateFileSystemEntries(root).Any()) throw new IOException("Refusing unmarked prepared cache directory.");
            Protocol.Atomic(Protocol.Below(root, Path.Combine(root, RootMarker)), new { schema = 1, package_id = Package, kind = "prepared_model_cache" });
        }
        ValidateRoot(root);
        var existing = TryGet(jobRoot, sourceSha, revitYear, revitBuild, replaceExisting, sourceIdentity);
        if (existing != null && !replaceExisting) return existing;
        string id = Guid.NewGuid().ToString("N"), directory = Protocol.Below(root, Path.Combine(root, id));
        System.IO.Directory.CreateDirectory(directory);
        string model = Protocol.Below(root, Path.Combine(directory, "model.rvt"));
        string ready = Protocol.Below(root, Path.Combine(directory, ReadyMarker));
        try {
            // SaveAs has completed on the Revit API thread, but Revit retains a
            // write-capable handle. Permit that handle and verify both snapshots.
            long size; string hash;
            using (var input = new FileStream(prepared, FileMode.Open, FileAccess.Read, FileShare.ReadWrite)) {
                size = input.Length; hash = Compat.Hex(Compat.Sha256(input)).ToLowerInvariant();
                input.Position = 0;
                using (var output = new FileStream(model, FileMode.CreateNew, FileAccess.Write, FileShare.None)) { input.CopyTo(output); output.Flush(true); }
                input.Position = 0;
                if (input.Length != size || Compat.Hex(Compat.Sha256(input)).ToLowerInvariant() != hash)
                    throw new IOException("Prepared RVT changed during cache publication.");
            }
            using (var input = new FileStream(model, FileMode.Open, FileAccess.Read, FileShare.Read))
                if (input.Length != size || Compat.Hex(Compat.Sha256(input)).ToLowerInvariant() != hash)
                    throw new IOException("Prepared RVT cache copy failed integrity verification.");
            if (size <= 0) throw new InvalidDataException("Empty copied model.");
            var descriptor = new { schema = 1, package_id = Package, kind = "prepared_model", entry_id = id, policy = !dependenciesVerified ? 3 : dependencyArray.Length > 0 ? 2 : 1, dependencies_verified = dependenciesVerified, dependencies = dependencyArray.Select(item => item.Descriptor()).ToArray(), source_sha256 = sourceSha, source_identity = sourceIdentity,
                revit_version = revitYear, revit_build = revitBuild, source_format = sourceFormat, model_file = "model.rvt", model_sha256 = hash,
                model_bytes = size, created_utc = DateTimeOffset.UtcNow.ToString("O", CultureInfo.InvariantCulture), warnings = warningArray, warning_records = recordArray };
            if (System.Text.Encoding.UTF8.GetByteCount(JsonSerializer.Serialize(descriptor, Protocol.Json)) > MaximumDescriptorBytes) throw new InvalidDataException("Prepared descriptor exceeds limit.");
            using var clonedRecords = JsonDocument.Parse(JsonSerializer.Serialize(recordArray));
            using (var dependencyCheck = JsonDocument.Parse(JsonSerializer.Serialize(dependencyArray.Select(item => item.Descriptor()).ToArray())))
                if (dependenciesVerified && !PreparedDependency.Matches(dependencyCheck.RootElement)) throw new IOException("Dependencies changed while saving prepared RVT.");
            Protocol.Atomic(ready, descriptor);
            PruneSuperseded(root, directory, sourceSha, sourceIdentity, revitYear, revitBuild);
            return new Entry { SourceSha256 = sourceSha, CreatedUtc = descriptor.created_utc, Directory = directory, ModelPath = model, SourceFormat = sourceFormat, ModelSha256 = hash, ModelBytes = size,
                Warnings = warningArray, WarningRecords = clonedRecords.RootElement.EnumerateArray().Select(x => x.Clone()).ToArray() };
        } catch {
            // Only files allocated by this invocation, never an existing entry.
            // On crash the absent ready marker still prevents reuse.
            try {
                NoLinks(directory);
                if (File.Exists(ready)) File.Delete(ready);
                if (File.Exists(model)) File.Delete(model);
                System.IO.Directory.Delete(directory, false);
            } catch (IOException) { } catch (UnauthorizedAccessException) { }
            throw;
        }
    }

    static bool ReadyDescriptor(JsonElement value, string id)
    {
        if (!Identity(value, "prepared_model") || Protocol.String(value, "entry_id") != id
            || (!Integer(value, "policy", 1) && !Integer(value, "policy", 2) && !Integer(value, "policy", 3))
            || Protocol.String(value, "model_file") != "model.rvt"
            || !IsHash(Protocol.String(value, "source_sha256")) || !IsHash(Protocol.String(value, "model_sha256"))
            || string.IsNullOrWhiteSpace(Protocol.String(value, "source_format"))
            || !value.TryGetProperty("model_bytes", out var bytes) || !bytes.TryGetInt64(out long size) || size <= 0
            || !DateTimeOffset.TryParseExact(Protocol.String(value, "created_utc"), "O", CultureInfo.InvariantCulture, DateTimeStyles.None, out _)
            || !value.TryGetProperty("warnings", out var warnings) || warnings.ValueKind != JsonValueKind.Array || warnings.EnumerateArray().Any(item => item.ValueKind != JsonValueKind.String)
            || !value.TryGetProperty("warning_records", out var records) || records.ValueKind != JsonValueKind.Array || records.EnumerateArray().Any(item => item.ValueKind != JsonValueKind.Object)) return false;
        if (Integer(value, "policy", 3) && (!value.TryGetProperty("dependencies_verified", out var verified) || verified.ValueKind != JsonValueKind.False)) return false;
        bool has = value.TryGetProperty("dependencies", out var dependencies);
        if (Integer(value, "policy", 2) && (!has || dependencies.ValueKind != JsonValueKind.Array || dependencies.GetArrayLength() == 0)) return false;
        return !has || PreparedDependency.ValidDescriptors(dependencies);
    }

    static void PruneSuperseded(string root, string keep, string sourceSha, string identity, string year, string build)
    {
        // Delete only fully verified owned snapshots of this same model/build.
        // Corrupt, unknown, foreign and currently locked entries remain untouched.
        foreach (var directory in System.IO.Directory.GetDirectories(root)) {
            if (directory == keep) continue;
            try {
                NoLinks(directory);
                string id = Path.GetFileName(directory);
                if (!Guid.TryParseExact(id, "N", out _) || id != id.ToLowerInvariant()) continue;
                string ready = Protocol.Below(root, Path.Combine(directory, ReadyMarker));
                using var record = ReadBounded(ready);
                var value = record.RootElement;
                if (!ReadyDescriptor(value, id) || identity.Length == 0 || Protocol.String(value, "source_identity") != identity
                    || Protocol.String(value, "revit_version") != year || Protocol.String(value, "revit_build") != build
                    || Protocol.String(value, "model_file") != "model.rvt"
) continue;
                var contents = System.IO.Directory.GetFileSystemEntries(directory);
                if (contents.Length != 2 || contents.Any(path => Path.GetFileName(path) != ReadyMarker && Path.GetFileName(path) != "model.rvt")) continue;
                string model = Protocol.Below(root, Path.Combine(directory, "model.rvt"));
                NoLinks(model);
                string expected = Protocol.String(value, "model_sha256");
                if (!IsHash(expected) || !value.TryGetProperty("model_bytes", out var bytes) || !bytes.TryGetInt64(out long size)) continue;
                using (var file = File.OpenRead(model)) if (file.Length != size || Compat.Hex(Compat.Sha256(file)).ToLowerInvariant() != expected) continue;
                File.Delete(model); File.Delete(ready); System.IO.Directory.Delete(directory, false);
            } catch (Exception ex) when (ex is IOException || ex is UnauthorizedAccessException || ex is JsonException || ex is InvalidDataException || ex is InvalidOperationException) { }
        }
    }

    static string CacheRoot(string jobRoot)
    {
        if (!Compat.FullyQualified(jobRoot)) throw new IOException("Absolute job path required.");
        string job = Compat.TrimSeparator(Path.GetFullPath(jobRoot)), session = Path.GetFileName(job);
        if (!Guid.TryParseExact(session, "D", out _)) throw new IOException("Invalid job identity.");
        NoLinks(job);
        using var marker = ReadBounded(Protocol.Below(job, Path.Combine(job, ".agr_revit_bridge_job.json")));
        if (!Integer(marker.RootElement, "schema", 1) || Protocol.String(marker.RootElement, "package_id") != Package || Protocol.String(marker.RootElement, "session_id") != session)
            throw new IOException("Invalid job marker.");
        string parent = Path.GetDirectoryName(job)!;
        return Protocol.Below(parent, Path.Combine(parent, "prepared_models"));
    }
    static void ValidateRoot(string root)
    {
        NoLinks(root);
        using var document = ReadBounded(Protocol.Below(root, Path.Combine(root, RootMarker)));
        if (!Identity(document.RootElement, "prepared_model_cache") || document.RootElement.EnumerateObject().Count() != 3)
            throw new InvalidDataException("Invalid prepared cache root marker.");
    }
    static void NoLinks(string path)
    {
        for (string? current = path; current != null; current = Path.GetDirectoryName(current))
            if ((File.Exists(current) || System.IO.Directory.Exists(current)) && (File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Filesystem links are forbidden in prepared cache paths.");
    }
    static JsonDocument ReadBounded(string path)
    {
        using var input = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read | FileShare.Delete);
        if (input.Length <= 0 || input.Length > MaximumDescriptorBytes) throw new InvalidDataException("Invalid prepared descriptor size.");
        var bytes = new byte[(int)input.Length]; Compat.ReadExactly(input, bytes, 0, bytes.Length);
        return JsonDocument.Parse(bytes);
    }
    static bool Identity(JsonElement value, string kind) => Integer(value, "schema", 1) && Protocol.String(value, "package_id") == Package && Protocol.String(value, "kind") == kind;
    static bool Integer(JsonElement value, string name, int expected) => value.ValueKind == JsonValueKind.Object && value.TryGetProperty(name, out var property) && property.ValueKind == JsonValueKind.Number && property.TryGetInt32(out int number) && number == expected;
    static bool IsHash(string value) => value.Length == 64 && value.All(c => (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'));
    static void ValidateKey(string sourceSha, string year, string build)
    {
        if (!IsHash(sourceSha) || year.Length != 4 || !year.All(c => c >= '0' && c <= '9') || string.IsNullOrWhiteSpace(build)) throw new InvalidDataException("Invalid prepared cache key.");
    }
}
