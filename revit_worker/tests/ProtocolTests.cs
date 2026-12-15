using System;
using System.IO;
using System.Linq;
using System.Text;
using System.Text.Json;
using System.Threading;
using System.Runtime.CompilerServices;
using XIVgate.RevitBridge;

static class ProtocolTests
{
    static int assertions;
    static void Check(bool condition, string label) { assertions++; if (!condition) throw new Exception(label); }
    static void Throws(Action action, string label) { bool failed = false; try { action(); } catch (ArgumentException) { failed = true; } catch (IOException) { failed = true; } catch (InvalidDataException) { failed = true; } Check(failed, label); }
    static byte[] Triangle(double[] values, long material)
    {
        using var stream = new MemoryStream();
        using var writer = new BinaryWriter(stream);
        foreach (double value in values) writer.Write(GeometryPrecision.ExportFloat(value));
        writer.Write(material); writer.Flush();
        return stream.ToArray();
    }
    static void GeometryPrecisionRegression()
    {
        double[] baseline = { 0, 0, 0, 0, 0, 1, 0, 0, 1, 0, 0, 0, 0, 1, 1, 0, 0, 1, 0, 0, 0, 1, 0, 1 };
        long material = (1L << 40) + 42;
        string Fingerprint(double[] values, long key) => Compat.Hex(Compat.Sha256(Triangle(values, key)));
        string expected = Fingerprint(baseline, material);
        var noise = (double[])baseline.Clone();
        noise[0] = 8.121508599369474e-16; noise[3] = -1.0584910974352248e-30;
        Check(Fingerprint(noise, material) == expected, "actual-scale tiny position/normal noise must share one binary prototype hash");
        noise[6] = -1e-9; noise[7] = 1e-9;
        Check(Fingerprint(noise, material) == expected, "all eight float channels use the documented near-zero floor");
        double negativeZero = BitConverter.Int64BitsToDouble(unchecked((long)0x8000000000000000UL));
        Check(BitConverter.GetBytes(GeometryPrecision.ExportFloat(negativeZero)).All(value => value == 0), "negative zero is serialized as positive zero");
        var uv = (double[])baseline.Clone(); uv[6] = 1e-5;
        Check(Fingerprint(uv, material) != expected, "real UV differences must remain distinct");
        var normal = (double[])baseline.Clone(); normal[3] = 1e-5;
        Check(Fingerprint(normal, material) != expected, "real normal differences must remain distinct");
        var longer = (double[])baseline.Clone(); longer[8] += 1e-5;
        Check(Fingerprint(longer, material) != expected, "different dimensions above tolerance must remain distinct");
        Check(Fingerprint(baseline, material + 1) != expected, "different 64-bit material keys must remain distinct");
        byte[] bytes = Triangle(baseline, material);
        Check(bytes.Length == 104 && BitConverter.ToInt64(bytes, 96) == material, "triangle layout and material int64 bytes remain unchanged");
        foreach (double value in new[] { 1.0001e-9, -1.0001e-9, 0.123456789123, -1234.56789 })
            Check(BitConverter.GetBytes(GeometryPrecision.ExportFloat(value)).SequenceEqual(BitConverter.GetBytes((float)value)), "nonzero float values above floor retain exact float32 bits");
    }
    static void TexturePropertyRegression()
    {
        Check(!TextureProperty.IsBitmap("thumbnail", "C:/MaterialThumbnails/chair.png"), "appearance UI thumbnail is not a rendered texture");
        Check(!TextureProperty.IsBitmap("appearance/0/THUMBNAIL/bitmap", "missing.png"), "thumbnail exclusion applies to exact nested segments before bitmap matching");
        Check(TextureProperty.IsBitmap("unifiedbitmap_Bitmap", "missing.png"), "missing real bitmap remains texture-sensitive");
        Check(TextureProperty.IsBitmap("diffuse/0/image", "missing.png"), "image file references remain textures without bitmap key");
        Check(TextureProperty.IsBitmap("thumbnail_diffuse", "actual.png"), "only exact thumbnail segments are excluded");
        Check(TextureProperty.IsBitmap("bitmap", "missing.texture"), "bitmap semantic keys retain unsupported or missing file references");
        Check(!TextureProperty.IsBitmap("surface/0/unifiedbitmap_MapChannel", "UVChannel_1"), "UV channel is not a bitmap");
        Check(!TextureProperty.IsBitmap("bitmap", "  "), "empty bitmap references are not textures");
    }
    static void TextureProjectLookupRegression(string root, string model)
    {
        string CreateTexture(params string[] parts)
        {
            string path = Path.Combine(parts);
            Directory.CreateDirectory(Path.GetDirectoryName(path)!);
            File.WriteAllBytes(path, new byte[] { 1 });
            return path;
        }

        string project = CreateTexture(model, "Data", "Textures", "pavers", "stone.png");
        CreateTexture(model, "vendor", "oldpavers", "stone.png");
        string direct = CreateTexture(model, "stone.png");
        string retained = CreateTexture(model, "model.Data", "textures", "from-cache.png");
        CreateTexture(root, "adjacent", "other-project.png");
        string old = Path.Combine(root, "former-location", "pavers", "stone.png");
        var lookup = new TextureLookup(model, Array.Empty<string>(), Array.Empty<string>());
        Check(lookup.Resolve("stone.png", out var match) == direct && match == TextureLookup.Match.Exact, "path relative to original RVT wins over indexed matches");
        Check(lookup.Resolve(old, out match) == project && match == TextureLookup.Match.Relocated, "whole path segments decide the longest shared suffix");
        Check(lookup.Resolve(retained, out match) == null && match == TextureLookup.Match.Missing, "sidecar cannot produce an exact or fallback match");
        Check(lookup.Resolve("other-project.png", out match) == null && match == TextureLookup.Match.Missing, "the project index does not visit sibling folders");
        Check(lookup.Resolve("//server/share/pavers/stone.png", out match) == null && match == TextureLookup.Match.Network, "network source cannot trigger local substitution");

        CreateTexture(model, "vendor", "pavers", "stone.png");
        Check(lookup.Resolve(old, out _) == project, "fallback index is reused during an export");
        var next = new TextureLookup(model, Array.Empty<string>(), Array.Empty<string>());
        Check(next.Resolve(old, out match) == null && match == TextureLookup.Match.Ambiguous, "equal suffix candidates make the next export ambiguous");
        var limited = new TextureLookup(model, Array.Empty<string>(), Array.Empty<string>(), maximumEntries: 1);
        Check(limited.Resolve(old, out match) == null && match == TextureLookup.Match.SearchIncomplete, "truncated index cannot claim a unique match");
        Check(limited.Resolve("stone.png", out match) == direct && match == TextureLookup.Match.Exact, "exact path is still usable after a bounded scan");
        var drive = new TextureLookup(Path.GetPathRoot(root)!, Array.Empty<string>(), Array.Empty<string>(), maximumEntries: 1);
        Check(drive.Resolve(Guid.NewGuid().ToString("N") + ".png", out match) == null && match == TextureLookup.Match.Missing, "the volume root is never recursively indexed");

        string appFolder = Path.Combine(root, "Revit program");
        Directory.CreateDirectory(appFolder);
        string renderOne = CreateTexture(root, "Текстуры", "configured.png");
        string renderTwo = CreateTexture(root, "Other Assets", "configured.png");
        string ini = Path.Combine(root, "profile", "Revit.ini");
        Directory.CreateDirectory(Path.GetDirectoryName(ini)!);
        File.WriteAllLines(ini, new[] { "[Other]", @"AdditionalRenderAppearancePaths=..\ignored", "[Directories]",
            @"; AdditionalRenderAppearancePaths=..\ignored",
            " additionalrenderappearancepaths = \"../Текстуры\" | " + Path.GetDirectoryName(renderTwo) + @" | ..\Текстуры | \\server\share" },
            System.Text.Encoding.Unicode);
        var renderRoots = TextureLookup.ReadRenderRoots(ini, appFolder);
        Check(renderRoots.SequenceEqual(new[] { Path.GetDirectoryName(renderOne), Path.GetDirectoryName(renderTwo) }), "read ordered absolute and Revit-relative rendering roots");
        var configured = new TextureLookup(model, Array.Empty<string>(), renderRoots);
        Check(configured.Resolve("configured.png", out match) == renderOne && match == TextureLookup.Match.Relocated, "Revit.ini search follows the configured order");
        Check(configured.Resolve(renderTwo, out match) == renderTwo && match == TextureLookup.Match.Exact, "an exact path takes precedence over Revit.ini order");

        string outside = CreateTexture(root, "outside-junction", "escaped.png");
        string junction = Path.Combine(model, "junction");
        var start = new System.Diagnostics.ProcessStartInfo("cmd.exe", "/d /v:off /c mklink /J \"%BRIDGE_TEXTURE_JUNCTION%\" \"%BRIDGE_TEXTURE_JUNCTION_TARGET%\"") {
            UseShellExecute = false, CreateNoWindow = true,
        };
        start.EnvironmentVariables["BRIDGE_TEXTURE_JUNCTION"] = junction;
        start.EnvironmentVariables["BRIDGE_TEXTURE_JUNCTION_TARGET"] = Path.GetDirectoryName(outside)!;
        try {
            using var command = System.Diagnostics.Process.Start(start)!;
            command.WaitForExit();
            Check(command.ExitCode == 0, "test junction was created");
            var linked = new TextureLookup(model, Array.Empty<string>(), Array.Empty<string>());
            Check(linked.Resolve("escaped.png", out match) == null && match == TextureLookup.Match.Missing, "project index does not follow junctions");
            Check(linked.Resolve(Path.Combine(junction, "escaped.png"), out match) == null && match == TextureLookup.Match.Missing, "direct lookup rejects junctions");
        } finally {
            if (Directory.Exists(junction)) Directory.Delete(junction);
        }
    }

    static void NativeInstanceRegression()
    {
        var valid = new NativeInstancePolicy(true);
        Check(valid.EnterInstance("native-symbol:variant-1", false), "first native root requests frame adoption before any geometry");
        Check(!valid.Safe, "native identity is not finalized while root is open");
        Check(!valid.EnterInstance("nested-child", false), "nested geometry cannot replace top-level native frame");
        valid.Polymesh(true); valid.LeaveInstance(); valid.LeaveInstance();
        Check(valid.Safe && valid.Key == "native-symbol:variant-1", "single native root owns nested polymesh and preserves exact variant key");
        var modified = new NativeInstancePolicy(false);
        Check(!modified.EnterInstance("same-type-but-modified", false), "modified/nonfamily geometry never adopts native frame");
        modified.Polymesh(true); modified.LeaveInstance();
        Check(!modified.Safe && modified.Key == "", "modified/nonfamily geometry never claims native sharing safety");
        var direct = new NativeInstancePolicy(true); direct.Polymesh(true);
        Check(!direct.EnterInstance("root-after-direct", true), "direct geometry before root prevents late frame adoption");
        direct.Polymesh(true); direct.LeaveInstance();
        Check(!direct.Safe && direct.Key == "", "a direct/root mixed piece cannot advertise native identity");
        var late = new NativeInstancePolicy(true); late.EnterInstance("root", false); late.Polymesh(true); late.LeaveInstance(); late.Polymesh(true);
        Check(!late.Safe && late.Key == "", "direct geometry after native root invalidates native identity");
        var multiple = new NativeInstancePolicy(true); multiple.EnterInstance("same-root", false); multiple.Polymesh(true); multiple.LeaveInstance();
        Check(!multiple.EnterInstance("same-root", true), "second native root cannot adopt another frame even with same key");
        multiple.Polymesh(true); multiple.LeaveInstance();
        Check(!multiple.Safe && multiple.Key == "", "multiple native roots cannot be mistaken for one symbol instance");
        var missing = new NativeInstancePolicy(true); missing.EnterInstance("", false); missing.Polymesh(true); missing.LeaveInstance();
        Check(!missing.Safe && missing.Key == "", "missing public symbol geometry identifier leaves raw geometry ungrouped");
        var empty = new NativeInstancePolicy(true); empty.EnterInstance("empty", false); empty.LeaveInstance();
        Check(!empty.Safe, "empty native root does not prove that piece geometry was inside it");
    }
    public static int Main(string[] args)
    {
        using var dependencies = FrameworkDependencies.Install(typeof(ProtocolTests).Assembly, Console.WriteLine);
        return Run(args);
    }
    [MethodImpl(MethodImplOptions.NoInlining)]
    static int Run(string[] args)
    {
        using(var curve = JsonDocument.Parse("{\"curve_detail\":15}")) Check(Protocol.CurveDetail(curve.RootElement)==15,"curve detail transmitted");
        using(var curve = JsonDocument.Parse("{}")) Check(Protocol.CurveDetail(curve.RootElement)==5,"legacy curve detail defaults to five");
        foreach(string invalid in new[]{"0","16","true","2.5"}) {
            using var curve=JsonDocument.Parse("{\"curve_detail\":"+invalid+"}");
            Throws(()=>Protocol.CurveDetail(curve.RootElement),"invalid curve detail rejected");
        }
        string root = Path.GetFullPath(args[0]); assertions += OfflineReferenceTests.Run(root); assertions += PreparedModelCacheTests.Run(root); assertions += SourceReplacementTests.Run(root);
        string sharingFile = Path.Combine(root, "atomic-sharing-" + Guid.NewGuid().ToString("N") + ".json");
        try {
            Protocol.Atomic(sharingFile, new { value = 1 });
            var reader = new FileStream(sharingFile, FileMode.Open, FileAccess.Read, FileShare.ReadWrite);
            var release = new Thread(() => { Thread.Sleep(100); reader.Dispose(); });
            release.Start();
            try { Protocol.Atomic(sharingFile, new { value = 2 }); }
            finally { release.Join(); reader.Dispose(); }
            using var updated = Protocol.Read(sharingFile);
            Check(updated.RootElement.GetProperty("value").GetInt32() == 2, "temporary Windows reader lock must not abort an operation");
            var elapsed = System.Diagnostics.Stopwatch.StartNew();
            bool blocked = false;
            using (var foreignReader = new FileStream(sharingFile, FileMode.Open, FileAccess.Read, FileShare.ReadWrite)) {
                try { Protocol.Atomic(sharingFile, new { value = 3 }); }
                catch (UnauthorizedAccessException) { blocked = true; }
                catch (IOException) { blocked = true; }
            }
            Check(blocked && elapsed.Elapsed.TotalSeconds < 4, "permanent access failure is bounded, never an infinite retry");
            using var preserved = Protocol.Read(sharingFile);
            Check(preserved.RootElement.GetProperty("value").GetInt32() == 2, "failed atomic replacement preserves the old response");
            Check(Directory.GetFiles(root, Path.GetFileName(sharingFile) + ".*.pending").Length == 0, "failed atomic replacement cleans its own pending file");
        } finally { if (File.Exists(sharingFile)) File.Delete(sharingFile); }
        string file = Path.Combine(root, "protocol-" + Guid.NewGuid().ToString("N") + ".json");
        try {
#if NETFRAMEWORK
            using (var scope = FrameworkDependencies.Install(typeof(ProtocolTests).Assembly)) {
                var resolve = typeof(FrameworkDependencies).GetMethod("Resolve", System.Reflection.BindingFlags.NonPublic | System.Reflection.BindingFlags.Instance)!;
                string unsafeName = System.Reflection.AssemblyName.GetAssemblyName(Path.Combine(root, "System.Runtime.CompilerServices.Unsafe.dll")).FullName;
                Check(resolve.Invoke(scope, new object?[] { null, new ResolveEventArgs(unsafeName) }) == null, "null caller is rejected after JSON-only bootstrap completes");
                Check(resolve.Invoke(scope, new object?[] { null, new ResolveEventArgs(unsafeName, typeof(string).Assembly) }) == null, "foreign framework/plugin requester is never redirected");
                var ownDependency = resolve.Invoke(scope, new object?[] { null, new ResolveEventArgs(unsafeName, typeof(ProtocolTests).Assembly) }) as System.Reflection.Assembly;
                Check(ownDependency != null && string.Equals(Path.GetDirectoryName(ownDependency.Location), root, StringComparison.OrdinalIgnoreCase), "own dependency resolves only from exact worker folder");
                Check(resolve.Invoke(scope, new object?[] { null, new ResolveEventArgs("RevitAPI, Version=24.0.0.0, Culture=neutral, PublicKeyToken=null", typeof(ProtocolTests).Assembly) }) == null, "Autodesk assemblies are never resolved or bundled by dependency scope");
            }
#endif
            string session = Guid.NewGuid().ToString(), request = Guid.NewGuid().ToString();
            GeometryPrecisionRegression();
            TexturePropertyRegression();
            NativeInstanceRegression();
            Check(OpenPolicy.NormalizeServerSnapshot(true, "RSN://example.invalid/project/model.rvt"), "server-origin local snapshot is detached before TransmissionData");
            Check(OpenPolicy.NormalizeServerSnapshot(true, "  rsn://example.invalid/model.rvt"), "server prefix is case insensitive");
            Check(!OpenPolicy.NormalizeServerSnapshot(true, @"C:\fixtures\central.rvt"), "disk central keeps existing local reference preparation");
            Check(!OpenPolicy.NormalizeServerSnapshot(false, ""), "non-workshared input keeps ordinary path");
            Check(OpenPolicy.PrepareLocalWorksharedCopy(true, false), "workshared local preparation precedes reference metadata reads");
            Check(!OpenPolicy.PrepareLocalWorksharedCopy(true, true), "explicit link-loading option is not silently overridden");
            Check(!OpenPolicy.PrepareLocalWorksharedCopy(false, false), "non-workshared files have no worksets to close");
            Check(Compat.Hex(Compat.Sha256(Encoding.UTF8.GetBytes("abc"))).ToLowerInvariant() == "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", "framework SHA256 adapter matches canonical fingerprint");
            using (var stream = new MemoryStream(new byte[] { 1, 2, 3, 4 })) {
                byte[] buffer = new byte[6]; Compat.ReadExactly(stream, buffer, 1, 4);
                Check(buffer[0] == 0 && buffer[1] == 1 && buffer[4] == 4 && buffer[5] == 0, "framework binary adapter fills only requested buffer region");
                Throws(() => Compat.ReadExactly(stream, buffer, 0, 1), "truncated binary adapter input fails clearly");
            }
            using var json = JsonDocument.Parse(JsonSerializer.Serialize(new { schema = 1, request_id = request, session_id = session, token = "secret", selection = new { include_ids = new[] { "9223372036854775806", "17", "17" } } }));
            var value = json.RootElement;
            Check(Protocol.Authenticated(value, "secret", session), "matching session");
            Check(Protocol.Authenticated(value, "secret", null), "initial session binding");
            Check(!Protocol.Authenticated(value, "other", session), "reject wrong token");
            Check(!Protocol.Authenticated(value, "secret", Guid.NewGuid().ToString()), "reject stale session");
            using var array = JsonDocument.Parse("[]");
            using var badSchema = JsonDocument.Parse("{\"schema\":\"1\"}");
            Check(!Protocol.Authenticated(array.RootElement, "secret", null), "reject array payload");
            Check(!Protocol.Authenticated(badSchema.RootElement, "secret", null), "reject schema string safely");
            var ids = Protocol.Selection(value);
            Check(ids.Count == 2 && ids.Contains(9223372036854775806), "64bit authoritative IDs without duplicate");
            foreach (string invalid in new[] { "{}", "{\"selection\":null}", "{\"selection\":{\"include_ids\":[]}}", "{\"selection\":{\"include_ids\":[17]}}", "{\"selection\":{\"include_ids\":[\"not-id\"]}}", "{\"selection\":{\"include_ids\":[\"9223372036854775808\"]}}" }) {
                using var bad = JsonDocument.Parse(invalid); Throws(() => Protocol.Selection(bad.RootElement), "reject invalid/empty selection");
            }
            Check(Protocol.Below(root, file) == file, "allow owned file");
            Throws(() => Protocol.Below(root, Path.Combine(root, "..", "escape.json")), "reject traversal");
            Throws(() => Protocol.Below(root, "relative.json"), "reject relative path");
            Throws(() => Protocol.Below(root, root + "-sibling\\file.json"), "reject sibling prefix");
            File.WriteAllText(file, "{\"name\":\"Окно\"}", new UTF8Encoding(true));
            using (var bom = Protocol.Read(file)) Check(Protocol.String(bom.RootElement, "name") == "Окно", "UTF8 BOM accepted");
            Protocol.Atomic(file, new { name = "Дверь" });
            using (var atomic = Protocol.Read(file)) Check(Protocol.String(atomic.RootElement, "name") == "Дверь", "atomic replacement complete");
            Check(Directory.GetFiles(root, Path.GetFileName(file) + ".*.pending").Length == 0, "pending files cleaned");
            string dialog = "Dialog_Revit_DocWarnDialog";
            Check(OpenPolicy.RebaseTransmittedCopy(true, true), "transmitted workshared copy uses local rebase open mode");
            Check(!OpenPolicy.RebaseTransmittedCopy(true, false), "ordinary workshared model retains detach mode");
            Check(!OpenPolicy.RebaseTransmittedCopy(false, true), "nonworkshared models do not use central resave mode");
            Check(!OpenPolicy.RebaseTransmittedCopy(true, true, true), "RSN central retains detach-preserve mode");
            foreach (var entry in new[] {
                ("TaskDialog_Views_Related_To_Analytical_Changed", 8),
                ("TaskDialog_Missing_Third_Party_Updater", 1001),
                ("TaskDialog_Missing_Third_Party_Updaters", 1001) }) {
                Check(WarningPolicy.OpeningCopyDialogResult(true, true, true, true, false, 0, entry.Item1) == entry.Item2, "known copy-opening dialog chooses close or nonpersistent continue");
                Check(WarningPolicy.OpeningCopyDialogResult(true, true, true, true, false, 3, entry.Item1) == entry.Item2, "normal second copy open remains supported");
                Check(WarningPolicy.OpeningCopyDialogResult(true, true, true, true, false, 4, entry.Item1) == null, "repeated loop stops for review");
                Check(WarningPolicy.OpeningCopyDialogResult(false, true, true, true, false, 0, entry.Item1) == null, "normal Revit is untouched");
                Check(WarningPolicy.OpeningCopyDialogResult(true, false, true, true, false, 0, entry.Item1) == null, "unauthenticated job is untouched");
                Check(WarningPolicy.OpeningCopyDialogResult(true, true, false, true, false, 0, entry.Item1) == null, "idle callback cannot acknowledge");
                Check(WarningPolicy.OpeningCopyDialogResult(true, true, true, false, false, 0, entry.Item1) == null, "export and foreign documents are untouched");
                Check(WarningPolicy.OpeningCopyDialogResult(true, true, true, true, true, 0, entry.Item1) == null, "captured model error blocks acknowledgement");
            }
            foreach (string unknown in new[] { "TaskDialog_Schema_Conflict_Upgrade", "TaskDialog_Unrecoverable_Error", "TaskDialog_Trust", "TaskDialog_License", "", "taskdialog_missing_third_party_updaters" })
                Check(WarningPolicy.OpeningCopyDialogResult(true, true, true, true, false, 0, unknown) == null, "unrecognized dialog stays visible");
            string optionalDialog = "TaskDialog_External_Tools_External_Tool_Failure";
            string optionalMessage = "Cannot start external application \"Application Dynamo Player For Revit\". Autodesk.";
            Check(WarningPolicy.DismissOptionalStartupFailure(true, true, true, false, optionalDialog, optionalMessage), "Dynamo startup failure may be closed in authenticated service startup");
            Check(!WarningPolicy.DismissOptionalStartupFailure(false, true, true, false, optionalDialog, optionalMessage), "normal user Revit is untouched");
            Check(!WarningPolicy.DismissOptionalStartupFailure(true, false, true, false, optionalDialog, optionalMessage), "unauthenticated startup is untouched");
            Check(!WarningPolicy.DismissOptionalStartupFailure(true, true, false, false, optionalDialog, optionalMessage), "opening/exporting documents is untouched");
            Check(!WarningPolicy.DismissOptionalStartupFailure(true, true, true, true, optionalDialog, optionalMessage), "optional startup dialog is only closed once");
            foreach (string other in new[] { "TaskDialog_Trust", "TaskDialog_License", "TaskDialog_Repair", "", optionalDialog.ToLowerInvariant() })
                Check(!WarningPolicy.DismissOptionalStartupFailure(true, true, true, false, other, optionalMessage), "nonexact dialog is never suppressed");
            foreach (string other in new[] { "Application Dynamo Player For Revit", "\"Dynamo For Revit\"", "\"XIVgate Revit Blender Bridge\"", "\"Application Dynamo Player For Revit Extra\"", "" })
                Check(!WarningPolicy.DismissOptionalStartupFailure(true, true, true, false, optionalDialog, other), "other or ambiguous application is never suppressed");
            Check(WarningPolicy.AcknowledgeDocumentWarning(true, true, true, true, false, dialog), "owned opening document warning allowed");
            Check(!WarningPolicy.AcknowledgeDocumentWarning(false, true, true, true, false, dialog), "inert application cannot acknowledge");
            Check(!WarningPolicy.AcknowledgeDocumentWarning(true, false, true, true, false, dialog), "unauthenticated operation cannot acknowledge");
            Check(!WarningPolicy.AcknowledgeDocumentWarning(true, true, false, true, false, dialog), "idle process cannot acknowledge");
            Check(!WarningPolicy.AcknowledgeDocumentWarning(true, true, true, false, false, dialog), "export or foreign phase cannot acknowledge");
            Check(!WarningPolicy.AcknowledgeDocumentWarning(true, true, true, true, true, dialog), "captured errors prevent dialog acknowledgement");
            foreach (string unknown in new[] { "Dialog_Revit_Trust", "Dialog_Revit_License", "Dialog_Revit_Repair", "TaskDialog_Warning", dialog.ToLowerInvariant(), "" })
                Check(!WarningPolicy.AcknowledgeDocumentWarning(true, true, true, true, false, unknown), "unknown or nonexact dialog never accepted");
            Check(WarningPolicy.DeleteWarning("Warning"), "warning can be deleted from failure queue");
            foreach (string severity in new[] { "Error", "DocumentCorruption", "None", "warning", "unknown" })
                Check(!WarningPolicy.DeleteWarning(severity), "nonwarning severity cannot be deleted");
            Check(WarningPolicy.IsError("Error") && WarningPolicy.IsError("DocumentCorruption") && !WarningPolicy.IsError("Warning"), "error severities classified");
            Check(WarningPolicy.RequestRollback(true, true, true), "committing owned error transaction can request rollback");
            Check(!WarningPolicy.RequestRollback(false, true, true), "inactive accessor cannot rollback");
            Check(!WarningPolicy.RequestRollback(true, false, true), "already rolling back cannot request new rollback");
            Check(!WarningPolicy.RequestRollback(true, true, false), "warnings do not request rollback");
            var cutId = Guid.NewGuid();
            bool CanRepair(bool opening = true, bool overwrite = false, bool cached = false, bool commit = true,
                bool attempted = false, int count = 1, string severity = "Error", Guid? id = null) =>
                WarningPolicy.AllowCutRecovery(opening, overwrite, cached, commit, attempted, count, severity, id ?? cutId, cutId);
            Check(CanRepair(), "single cut failure during copy opening");
            Check(!CanRepair(opening: false), "no export repair");
            Check(!CanRepair(overwrite: true), "no source replacement");
            Check(!CanRepair(cached: true), "no cached copy repair");
            Check(!CanRepair(commit: false), "no repair during rollback");
            Check(!CanRepair(attempted: true), "no repair loop");
            Check(!CanRepair(count: 2), "no mixed failures");
            Check(!CanRepair(severity: "DocumentCorruption"), "never resolve corruption");
            Check(!CanRepair(id: Guid.NewGuid()), "no unrelated failures");
            var wake = new RequestWakeGate();
            Check(!wake.Pending, "quiet dispatcher has no work");
            wake.Signal(); long oldVersion = wake.Version; wake.Signal();
            Check(wake.Pending && wake.Version > oldVersion, "duplicate notifications retain newest generation");
            Check(wake.Complete(oldVersion, "Accepted") && wake.Pending, "accepting older generation cannot lose newer request");
            Check(!wake.Complete(wake.Version, "Pending") && !wake.Pending, "pending external event coalesces newest request");
            wake.Signal();
            Check(wake.Complete(wake.Version, "TimedOut") && wake.Pending, "synchronization timeout retries queued request");
            Check(!wake.Complete(wake.Version, "Accepted") && !wake.Pending, "successful retry clears wake without polling");
            wake.Signal();
            for (int attempt = 0; attempt < 7; attempt++) Check(wake.Complete(wake.Version, "Denied"), "bounded retry remains available");
            Check(!wake.Complete(wake.Version, "Denied") && wake.Pending, "retry exhaustion preserves durable request without busy loop");
            wake.Signal(); Check(wake.Complete(wake.Version, "TimedOut"), "new file notification resets retry budget");
            wake.Stop(); wake.Signal();
            Check(!wake.Pending && !wake.Complete(wake.Version, "Accepted"), "disposed dispatcher cannot schedule new work");
            var readRetry = new RequestReadRetryGate();
            Check(readRetry.TryRetry(), "first transient read error can retry without another file notification");
            readRetry.Reset();
            for (int attempt = 0; attempt < 8; attempt++) Check(readRetry.TryRetry(), "bounded request-read retry available");
            Check(!readRetry.TryRetry() && !readRetry.TryRetry(), "persistent read errors stop retrying");
            readRetry.Reset(); Check(readRetry.TryRetry(), "valid read or new filesystem notification resets read retry budget");
            string watchRoot = Path.Combine(root, "wake-" + Guid.NewGuid().ToString("N"));
            Directory.CreateDirectory(watchRoot);
            string watchFile = Path.Combine(watchRoot, "request.json");
            try {
                using var first = new ManualResetEventSlim();
                using var second = new ManualResetEventSlim();
                using var retriedRead = new ManualResetEventSlim();
                int retryReads = 0;
                RequestWake? capturedWatcher = null;
                using var actualWatcher = new RequestWake(watchRoot, () => {
                    using var payload = Protocol.Read(watchFile);
                    if (Protocol.String(payload.RootElement, "value") == "first") first.Set();
                    if (Protocol.String(payload.RootElement, "value") == "second") second.Set();
                    if (Protocol.String(payload.RootElement, "value") == "retry") {
                        try {
                            if (Interlocked.Increment(ref retryReads) == 1) throw new IOException("Simulated transient sharing violation after accepted wake");
                            capturedWatcher!.ReadSucceeded();
                            retriedRead.Set();
                        } catch (IOException) { capturedWatcher!.ScheduleReadRetry(); }
                    }
                    return "Accepted";
                }, _ => { });
                capturedWatcher = actualWatcher;
                Protocol.Atomic(watchFile, new { value = "first" });
                Check(first.Wait(3000), "atomic creation triggers asynchronous wake without UI activity");
                Protocol.Atomic(watchFile, new { value = "second" });
                Check(second.Wait(3000), "atomic replacement triggers another wake without Idling");
                Protocol.Atomic(watchFile, new { value = "retry" });
                Check(retriedRead.Wait(3000) && retryReads >= 2, "accepted wake with one IOException retries to success without another file write");
            } finally {
                if (File.Exists(watchFile)) File.Delete(watchFile);
                Directory.Delete(watchRoot);
            }
            string textureRoot = Path.Combine(root, "textures-" + Guid.NewGuid().ToString("N"));
            string native = Path.Combine(textureRoot, "native"), x86 = Path.Combine(textureRoot, "x86"), modelFolder = Path.Combine(textureRoot, "source");
            string concrete = "Concrete.Cast-In-Place.Flat.Grey.1.jpg", gravel = "Sitework.Planting.Gravel.Mixed.png";
            string concrete3 = Path.Combine(native, "3", "Mats", concrete), concrete1 = Path.Combine(native, "1", "Mats", concrete), gravel1 = Path.Combine(native, "1", "Mats", gravel);
            try {
                Directory.CreateDirectory(Path.GetDirectoryName(concrete3)!);
                Directory.CreateDirectory(Path.GetDirectoryName(concrete1)!);
                Directory.CreateDirectory(modelFolder);
                File.WriteAllBytes(concrete3, new byte[] { 3, 3 }); File.WriteAllBytes(concrete1, new byte[] { 1, 1 }); File.WriteAllBytes(gravel1, new byte[] { 1, 2 });
                string oldConcrete = Path.Combine(textureRoot, "missing", "Autodesk Shared", "Materials", "Textures", "3", "Mats", concrete);
                string oldGravel = Path.Combine(textureRoot, "missing", "Autodesk Shared", "Materials", "Textures", "1", "Mats", gravel);
                var lookup = new TextureLookup(modelFolder, new[] { native, x86 }, Array.Empty<string>());
                Check(lookup.Resolve(oldConcrete.Replace(@"Textures\", @"Textures\\"), out _) == concrete3, "mixed repeated separator after library root");
                Check(lookup.Resolve(oldConcrete, out var match) == concrete3 && match == TextureLookup.Match.Relocated, "relocate x86 Concrete by exact version 3 suffix");
                Check(lookup.Resolve(oldGravel.Replace('\\', '/'), out match) == gravel1 && match == TextureLookup.Match.Relocated, "relocate Gravel with mixed slash style");
                Check(lookup.Resolve(oldConcrete.Replace("Autodesk Shared", "AUTODESK SHARED"), out _) == concrete3, "library marker is case insensitive");
                Check(lookup.Resolve(Path.Combine("3", "Mats", concrete), out _) == concrete3, "relative library suffix preserves resolution version");
                Check(lookup.Resolve(concrete1, out match) == concrete1 && match == TextureLookup.Match.Exact, "existing exact source takes precedence");
                string missingVersion = oldConcrete.Replace(Path.DirectorySeparatorChar + "3" + Path.DirectorySeparatorChar, Path.DirectorySeparatorChar + "2" + Path.DirectorySeparatorChar);
                Check(lookup.Resolve(missingVersion, out match) == null && match == TextureLookup.Match.Missing, "missing version is never silently changed to another quality");
                Check(lookup.Resolve(concrete, out match) == null && match == TextureLookup.Match.Ambiguous, "duplicate resolution basenames remain ambiguous");
                Check(lookup.Resolve(gravel, out match) == gravel1 && match == TextureLookup.Match.Relocated, "unique basename fallback remains available");
                string mirror = Path.Combine(x86, "3", "Mats", concrete); Directory.CreateDirectory(Path.GetDirectoryName(mirror)!);
                File.WriteAllBytes(mirror, new byte[] { 3, 3 });
                Check(lookup.Resolve(oldConcrete, out match) == concrete3 && match == TextureLookup.Match.Relocated, "identical exact library mirrors are interchangeable");
                File.WriteAllBytes(mirror, new byte[] { 9, 9 });
                Check(lookup.Resolve(oldConcrete, out match) == null && match == TextureLookup.Match.Ambiguous, "conflicting exact library copies are not guessed");
                TextureProjectLookupRegression(textureRoot, modelFolder);
            } finally {
                // Delete only this uniquely named fixture below the caller-approved output directory.
                if (!Path.GetFullPath(textureRoot).StartsWith(Compat.TrimSeparator(root) + Path.DirectorySeparatorChar, StringComparison.OrdinalIgnoreCase)) throw new IOException("Unsafe fixture cleanup path");
                foreach (string fixtureFile in Directory.GetFiles(textureRoot, "*", SearchOption.AllDirectories)) File.Delete(fixtureFile);
                foreach (string fixtureDir in Directory.GetDirectories(textureRoot, "*", SearchOption.AllDirectories).OrderByDescending(p => p.Length)) Directory.Delete(fixtureDir);
                Directory.Delete(textureRoot);
            }
            Console.WriteLine("PASS: " + assertions + " protocol assertions"); return 0;
        } finally { if (File.Exists(file)) File.Delete(file); }
    }
}
