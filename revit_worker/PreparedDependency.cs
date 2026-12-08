using System;
using System.IO;
using System.Linq;
using System.Text.Json;
using System.Text.RegularExpressions;

namespace XIVgate.RevitBridge;

// Fingerprint only local regular files. Never resolve a server/UNC resource.
public sealed class PreparedDependency
{
    public string Path { get; private set; } = "";
    public bool Exists { get; private set; }
    public long Bytes { get; private set; }
    public string Sha256 { get; private set; } = "";

    public static PreparedDependency Capture(string path)
    {
        if (!Regex.IsMatch(path, @"^[A-Za-z]:[\\/]")) throw new IOException("Prepared dependency must be a local absolute path.");
        path = System.IO.Path.GetFullPath(path);
        if (new DriveInfo(System.IO.Path.GetPathRoot(path)!).DriveType == DriveType.Network)
            throw new IOException("Network dependency cannot be fingerprinted offline.");
        for (string? current = path; current != null; current = System.IO.Path.GetDirectoryName(current))
            if ((File.Exists(current) || Directory.Exists(current)) && (File.GetAttributes(current) & FileAttributes.ReparsePoint) != 0)
                throw new IOException("Dependency links/junctions are forbidden.");
        try {
            using var input = new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.Read);
            if (input.Length > 4L * 1024 * 1024 * 1024) throw new IOException("Dependency exceeds verification limit.");
            return new PreparedDependency { Path = path, Exists = true, Bytes = input.Length, Sha256 = Compat.Hex(Compat.Sha256(input)).ToLowerInvariant() };
        } catch (FileNotFoundException) { return new PreparedDependency { Path = path }; }
          catch (DirectoryNotFoundException) { return new PreparedDependency { Path = path }; }
    }

    public object Descriptor() => new { path = Path, exists = Exists, bytes = Bytes, sha256 = Sha256 };

    public static bool ValidDescriptors(JsonElement entries)
    {
        if (entries.ValueKind != JsonValueKind.Array || entries.GetArrayLength() > 256) return false;
        foreach (var item in entries.EnumerateArray()) {
            if (item.ValueKind != JsonValueKind.Object || item.EnumerateObject().Count() != 4
                || !item.TryGetProperty("path", out var path) || path.ValueKind != JsonValueKind.String
                || !Regex.IsMatch(path.GetString() ?? "", @"^[A-Za-z]:[\\/]")
                || !item.TryGetProperty("sha256", out var sha) || sha.ValueKind != JsonValueKind.String
                || !item.TryGetProperty("exists", out var exists) || (exists.ValueKind != JsonValueKind.True && exists.ValueKind != JsonValueKind.False)
                || !item.TryGetProperty("bytes", out var bytes) || !bytes.TryGetInt64(out long size) || size < 0 || size > 4L*1024*1024*1024) return false;
            if (exists.GetBoolean() ? !Regex.IsMatch(sha.GetString() ?? "", "^[0-9a-f]{64}$") : size != 0 || sha.GetString() != "") return false;
        }
        return true;
    }
    public static bool Matches(JsonElement entries)
    {
        if (!ValidDescriptors(entries)) return false;
        foreach (var item in entries.EnumerateArray()) {
            var current = Capture(Protocol.String(item, "path"));
            if (current.Exists != item.GetProperty("exists").GetBoolean() || current.Bytes != item.GetProperty("bytes").GetInt64() || current.Sha256 != Protocol.String(item, "sha256")) return false;
        }
        return true;
    }
}
