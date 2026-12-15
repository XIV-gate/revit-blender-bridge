using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;

namespace XIVgate.RevitBridge;

internal sealed class TextureLookup
{
    const string Marker = "Autodesk Shared\\Materials\\Textures\\";
    const StringComparison PathComparison = StringComparison.OrdinalIgnoreCase;
    const FileAttributes ExcludedAttributes = FileAttributes.ReparsePoint | FileAttributes.System;
    static readonly char Separator = Path.DirectorySeparatorChar;
    readonly string sourceDirectory;
    readonly string[] libraryRoots, additionalRoots;
    readonly int maximumEntries;
    readonly Dictionary<string, bool> localDrives = new(StringComparer.OrdinalIgnoreCase);
    Dictionary<string, List<string>>? filesByName;
    bool incomplete;

    internal enum Match { Missing, Exact, Relocated, Ambiguous, SearchIncomplete, Network }

    public TextureLookup(string sourceDirectory, IEnumerable<string> libraryRoots, IEnumerable<string> additionalRoots, int maximumEntries = 50_000)
    {
        this.sourceDirectory = Compat.TrimSeparator(Path.GetFullPath(sourceDirectory));
        this.libraryRoots = libraryRoots.Select(Compat.TrimSeparator).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        this.additionalRoots = additionalRoots.Select(Compat.TrimSeparator).Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
        this.maximumEntries = maximumEntries;
    }

    public string? Resolve(string source, out Match match)
    {
        match = Match.Missing;
        if (string.IsNullOrWhiteSpace(source)) return null;
        if (source.Contains("://", StringComparison.Ordinal)) {
            match = Match.Network;
            return null;
        }
        source = Normalize(source);
        bool absolute = Compat.FullyQualified(source);
        if (source.StartsWith(new string(Separator, 2), StringComparison.Ordinal) ||
            (absolute && !IsLocal(source))) {
            match = Match.Network;
            return null;
        }
        if (Path.IsPathRooted(source) && !absolute) return null;
        string direct = Path.GetFullPath(absolute ? source : Path.Combine(sourceDirectory, source));
        if (IsLocal(direct) && SafePath(direct, directory: false)) {
            match = Match.Exact;
            return direct;
        }

        string windowsPath = source.Replace(Separator, '\\');
        int marker = windowsPath.IndexOf(Marker, PathComparison);
        string? librarySuffix = marker >= 0 ? Normalize(windowsPath.Substring(marker + Marker.Length)).TrimStart(Separator) : !absolute ? source : null;
        if (!string.IsNullOrEmpty(librarySuffix)) {
            var exactLibraries = libraryRoots.Select(root => FileUnder(root, librarySuffix!))
                .OfType<string>().Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
            if (exactLibraries.Length > 0) {
                // Revit may install byte-identical native and x86 mirrors.
                if (exactLibraries.Length > 1 && exactLibraries.Select(Signature).Distinct().Skip(1).Any()) {
                    match = Match.Ambiguous;
                    return null;
                }
                match = Match.Relocated;
                return exactLibraries[0];
            }
        }

        string suffix = marker >= 0 ? librarySuffix! : absolute ? direct.Substring(Path.GetPathRoot(direct)!.Length) :
            IsBelow(direct, sourceDirectory) ? direct.Substring(sourceDirectory.TrimEnd(Separator).Length + 1) : RelativePart(source);
        while (!string.IsNullOrEmpty(suffix)) {
            // Revit searches its explicit rendering directories in the user's configured order.
            foreach (string root in additionalRoots) {
                var configured = FileUnder(root, suffix);
                if (configured != null) {
                    match = Match.Relocated;
                    return configured;
                }
            }

            var indexed = FindIndexed(suffix, out match);
            if (match != Match.Missing) return indexed;
            if (marker >= 0) break; // The Autodesk library version and resolution are part of the asset identity.
            int separator = suffix.IndexOf(Separator);
            if (separator < 0) break;
            suffix = suffix.Substring(separator + 1);
        }
        return null;
    }

    string? FindIndexed(string suffix, out Match match)
    {
        if (filesByName == null) {
            filesByName = new Dictionary<string, List<string>>(StringComparer.OrdinalIgnoreCase);
            if (CanSearchModelDirectory(sourceDirectory)) Index(sourceDirectory);
            foreach (string root in libraryRoots) {
                if (!string.Equals(root, sourceDirectory, PathComparison)) Index(root);
            }
        }
        if (incomplete) {
            match = Match.SearchIncomplete;
            return null;
        }
        match = Match.Missing;
        if (!filesByName.TryGetValue(Path.GetFileName(suffix)!, out var candidates)) return null;
        string? found = null;
        foreach (string candidate in candidates) {
            if (!candidate.EndsWith(Separator + suffix, PathComparison) || !SafePath(candidate, directory: false)) continue;
            if (found != null && !string.Equals(found, candidate, PathComparison)) {
                match = Match.Ambiguous;
                return null;
            }
            found = candidate;
        }
        if (found != null) match = Match.Relocated;
        return found;
    }

    void Index(string root)
    {
        if (!IsLocal(root) || !SafePath(root, directory: true)) return;
        var pending = new Stack<(DirectoryInfo Directory, int Depth)>();
        pending.Push((new DirectoryInfo(root), 0));
        int entries = 0;
        while (pending.Count > 0) {
            var (directory, depth) = pending.Pop();
            try {
                foreach (var item in directory.EnumerateFileSystemInfos()) {
                    if (++entries > maximumEntries) {
                        incomplete = true;
                        return;
                    }
                    var attributes = item.Attributes;
                    if ((attributes & ExcludedAttributes) != 0) continue;
                    if ((attributes & FileAttributes.Directory) != 0) {
                        if (depth < 8 && !ExcludedDirectory(item.Name)) pending.Push(((DirectoryInfo)item, depth + 1));
                        continue;
                    }
                    if (!filesByName!.TryGetValue(item.Name, out var files)) filesByName.Add(item.Name, files = new List<string>());
                    files.Add(item.FullName);
                }
            } catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) {
                incomplete = true;
            }
        }
    }

    string? FileUnder(string root, string suffix)
    {
        if (!IsLocal(root) || Path.IsPathRooted(suffix)) return null;
        string candidate = Path.GetFullPath(Path.Combine(root, suffix));
        return IsBelow(candidate, root) && SafePath(candidate, directory: false) ? candidate : null;
    }

    bool IsLocal(string path)
    {
        string? drive = Path.GetPathRoot(path);
        if (string.IsNullOrEmpty(drive) || drive.StartsWith(new string(Separator, 2), StringComparison.Ordinal)) return false;
        if (!localDrives.TryGetValue(drive!, out bool local)) {
            var type = new DriveInfo(drive!).DriveType;
            localDrives[drive!] = local = type != DriveType.Network && type != DriveType.Unknown;
        }
        return local;
    }

    static bool CanSearchModelDirectory(string path)
    {
        if (string.Equals(Compat.TrimSeparator(path), Path.GetPathRoot(path), PathComparison)) return false;
        foreach (var folder in new[] { Environment.SpecialFolder.Windows, Environment.SpecialFolder.ProgramFiles,
            Environment.SpecialFolder.ProgramFilesX86, Environment.SpecialFolder.CommonApplicationData,
            Environment.SpecialFolder.ApplicationData, Environment.SpecialFolder.LocalApplicationData }) {
            string special = Environment.GetFolderPath(folder);
            if (special.Length > 0 && (string.Equals(path, special, PathComparison) || IsBelow(path, special))) return false;
        }
        string user = Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        string? users = user.Length == 0 ? null : Path.GetDirectoryName(user);
        return !string.Equals(path, user, PathComparison) && (users == null ||
            (!string.Equals(path, users, PathComparison) && (!IsBelow(path, users) || IsBelow(path, user))));
    }

    static bool SafePath(string path, bool directory)
    {
        var parts = new Stack<string>();
        string drive = Path.GetPathRoot(path)!;
        for (string? p = path; p != null && p.Length > drive.Length; p = Path.GetDirectoryName(p)) parts.Push(p);
        if (parts.Count == 0) return false;
        try {
            while (parts.Count > 0) {
                string part = parts.Pop();
                bool expectDirectory = directory || parts.Count > 0;
                if (expectDirectory && ExcludedDirectory(Path.GetFileName(part)!)) return false;
                var attributes = File.GetAttributes(part);
                if ((attributes & ExcludedAttributes) != 0 || ((attributes & FileAttributes.Directory) != 0) != expectDirectory) return false;
            }
            return true;
        } catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) {
            return false;
        }
    }

    static bool ExcludedDirectory(string name) =>
        name.EndsWith(".Data", PathComparison) || string.Equals(name, ".git", PathComparison) ||
        string.Equals(name, ".svn", PathComparison);
    static bool IsBelow(string path, string root) =>
        path.StartsWith(root.TrimEnd(Separator) + Separator, PathComparison);
    static string Normalize(string path) => path.Replace('/', Separator).Replace('\\', Separator);

    static string RelativePart(string path)
    {
        var components = path.Split(Separator);
        return string.Join(Separator.ToString(), components.SkipWhile(s => s == "." || s == ".." || s.Length == 0));
    }

    static string Signature(string path)
    {
        using var file = File.OpenRead(path);
        return Compat.Hex(Compat.Sha256(file));
    }

    internal static string[] ReadRenderRoots(string ini, string applicationFolder)
    {
        try {
            bool directories = false;
            foreach (var raw in File.ReadLines(ini)) {
                string line = raw.Trim();
                if (line.Length == 0 || line[0] == ';' || line[0] == '#') continue;
                if (line[0] == '[' && line.EndsWith("]", StringComparison.Ordinal)) {
                    directories = string.Equals(line, "[Directories]", PathComparison);
                    continue;
                }
                int equals = line.IndexOf('=');
                if (!directories || equals < 0 || !string.Equals(line.Substring(0, equals).Trim(), "AdditionalRenderAppearancePaths", PathComparison)) continue;
                var result = new List<string>();
                foreach (string value in line.Substring(equals + 1).Split('|')) {
                    string path = Normalize(value.Trim().Trim('"'));
                    if (path.Length == 0 || path.StartsWith(new string(Separator, 2), StringComparison.Ordinal)) continue;
                    if (Path.IsPathRooted(path) && !Compat.FullyQualified(path)) continue;
                    try {
                        result.Add(Compat.TrimSeparator(Path.GetFullPath(Path.Combine(applicationFolder, path))));
                    } catch (Exception e) when (e is ArgumentException || e is NotSupportedException || e is PathTooLongException) {
                        // Ignore a malformed entry while retaining the other configured directories.
                    }
                }
                return result.Distinct(StringComparer.OrdinalIgnoreCase).ToArray();
            }
        } catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) {
            // A profile may be absent on the first launch or inaccessible.
        }
        return Array.Empty<string>();
    }
}
