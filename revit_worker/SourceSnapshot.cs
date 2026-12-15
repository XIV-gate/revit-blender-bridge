using System;
using System.IO;

namespace XIVgate.RevitBridge;

// Revit may retain a write handle. Read only the saved bytes, then reopen by
// name to catch in-place edits as well as an atomic Save As during the copy.
public static class SourceSnapshot
{
    static FileStream Open(string path)
    {
        try {
            return new FileStream(path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
        } catch (IOException error) when ((error.HResult & 0xffff) is 32 or 33) {
            throw new IOException("RVT заблокирован для чтения. Завершите сохранение в Revit и повторите импорт. Если блокировка осталась, закройте файл.", error);
        }
    }

    public static void Verify(string path, string expected)
    {
        using var current = Open(path);
        if (Compat.Hex(Compat.Sha256(current)).ToLowerInvariant() != expected)
            throw new IOException("RVT изменился во время подготовки. Дождитесь сохранения и повторите импорт.");
    }

    public static string Copy(string source, string destination)
    {
        using (var input = Open(source))
        using (var output = new FileStream(destination, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            input.CopyTo(output);
        using var saved = File.OpenRead(destination);
        string hash = Compat.Hex(Compat.Sha256(saved)).ToLowerInvariant();
        Verify(source, hash);
        return hash;
    }
}
