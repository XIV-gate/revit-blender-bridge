using System;
using System.IO;
using System.Linq;
using System.Collections.Generic;
using System.Security.Cryptography;
using System.Text.Json;
using Autodesk.Revit.DB;
using Autodesk.Revit.DB.Visual;

namespace XIVgate.RevitBridge;

// CustomExporter is driven synchronously by Revit on its API thread.
internal sealed class GeometryExporter : IPhotoRenderContext
{
    readonly Document doc;
    readonly string output, sourceDirectory;
    readonly BinaryWriter binary;
    readonly HashSet<long> selection;
    readonly Func<bool> canceled;
    readonly List<string> warnings;
    readonly Stack<Transform> transforms = new();
    readonly Stack<Frame> elements = new();
    readonly Stack<Piece?> instanceOwners = new();
    readonly Dictionary<string, int> hashes = new();
    readonly List<object> prototypes = new(), occurrences = new();
    readonly Dictionary<long, object> materials = new();
    readonly Dictionary<string, long> materialSignatures = new();
    // Valid material IDs are scoped to one read-only view export. Links are skipped.
    // Preserve overrides and never reuse synthetic/default materials by ID.
    readonly Dictionary<(long Id, int Rgb, double Transparency, double Smoothness), long> viewMaterials = new();
    readonly HashSet<long> exported = new();
    readonly Dictionary<long, long> childOwners = new();
    readonly Dictionary<long, HashSet<long>> ownerAncestors = new();
    readonly Dictionary<long, Piece> pieces = new();
    readonly FileStream spool;
    readonly Dictionary<string, string?> textureCache = new(StringComparer.OrdinalIgnoreCase);
    sealed record CacheDependency(string path, string sha256, long size);
    readonly SortedDictionary<string, CacheDependency> cacheDependencies = new(StringComparer.OrdinalIgnoreCase);
    bool unresolvedTextures, relocatedTextures;
    TextureLookup? textureLookup;
    long material = -1, triangles, visitedElements, materialCallbacks;
    readonly int curveDetail;
    readonly HashSet<long> isolation = new();
    sealed class Piece
    {
        public Element Element = null!;
        public Transform Transform = null!;
        public string? ParentId;
        public MemoryStream Stream = new();
        public BinaryWriter Writer = null!;
        public int Triangles;
        public HashSet<string> SourceIds = new();
        public List<(long Offset, int Bytes)> Segments = new();
        public NativeInstancePolicy Native = null!;
    }
    sealed record Frame(long Id, Piece? Target);
    GeometryExporter(Document doc, string output, string source, BinaryWriter binary, HashSet<long> selection, Func<bool> canceled, List<string> warnings, int curveDetail)
    {
        this.curveDetail = curveDetail;
        this.doc = doc; this.output = output; sourceDirectory = Path.GetDirectoryName(source)!;
        this.binary = binary; this.selection = selection; this.canceled = canceled; this.warnings = warnings;
        transforms.Push(Transform.Identity);
        BuildOwnership();
        BuildIsolation();
        spool = new FileStream(Path.Combine(output, ".geometry-spool.pending"), FileMode.CreateNew, FileAccess.ReadWrite, FileShare.None);
    }
    void BuildOwnership()
    {
        foreach (long owner in selection.OrderBy(x => x)) {
            var queue = new Queue<ElementId>(); queue.Enqueue(new ElementId(owner));
            var visited = new HashSet<long>();
            while (queue.Count > 0) {
                var id = queue.Dequeue(); if (!visited.Add(id.Value)) continue;
                var e = doc.GetElement(id); if (e == null) continue;
                var children = OwnedChildren(e);
                foreach (var child in children) {
                    if (child == ElementId.InvalidElementId) continue;
                    // A selected child owns its own mesh, yet deselecting it while keeping this
                    // selected ancestor changes the ancestor's geometry on the next Revit export.
                    // Record that selection dependency before the independent-ownership stop.
                    if (child.Value != owner) {
                        if (!ownerAncestors.TryGetValue(child.Value, out var ancestors)) ownerAncestors.Add(child.Value, ancestors = new HashSet<long>());
                        ancestors.Add(owner);
                    }
                    if (selection.Contains(child.Value)) continue;
                    if (!childOwners.ContainsKey(child.Value)) childOwners.Add(child.Value, owner);
                    queue.Enqueue(child);
                }
            }
        }
    }
    static IEnumerable<ElementId> OwnedChildren(Element e)
    {
        if (e is AssemblyInstance assembly) return assembly.GetMemberIds();
        if (e is Group group) return group.GetMemberIds();
        if (e is Wall wall && wall.CurtainGrid != null) return wall.CurtainGrid.GetPanelIds().Concat(wall.CurtainGrid.GetMullionIds());
        if (e is FamilyInstance family) return family.GetSubComponentIds();
        if (e is Autodesk.Revit.DB.Architecture.Railing railing) return railing.GetHandRails().Concat(new[] { railing.TopRail });
        if (e is Autodesk.Revit.DB.Architecture.Stairs stairs) return stairs.GetStairsRuns().Concat(stairs.GetStairsLandings()).Concat(stairs.GetStairsSupports());
        return Array.Empty<ElementId>();
    }
    void BuildIsolation()
    {
        // Visibility is deliberately broader than mesh ownership. Keeping an enclosing
        // group/assembly/shared family allows Revit to reach an independently selected
        // child. Its siblings remain unowned and cannot enter the selected mesh.
        // Autodesk requires every member of nested groups in the isolation set.
        var queue = new Queue<ElementId>(selection.Select(id => new ElementId(id)));
        while (queue.Count > 0) {
            var id = queue.Dequeue();
            if (id == ElementId.InvalidElementId || !isolation.Add(id.Value)) continue;
            var element = doc.GetElement(id);
            if (element == null) { isolation.Remove(id.Value); continue; }
            foreach (var child in OwnedChildren(element)) queue.Enqueue(child);
            queue.Enqueue(element.GroupId);
            queue.Enqueue(element.AssemblyInstanceId);
            if (element is FamilyInstance family) {
                if (family.SuperComponent != null) queue.Enqueue(family.SuperComponent.Id);
                if (family.Host is Wall host && host.CurtainGrid != null) queue.Enqueue(host.Id);
            }
        }
    }
    public static void Run(Document doc, string output, HashSet<long> selection, object source, string original, string detail, Func<bool> canceled, List<string> warnings, int curveDetail = 5)
    {
        if(curveDetail<1 || curveDetail>15) throw new ArgumentOutOfRangeException(nameof(curveDetail));
        string manifest = Path.Combine(output, "manifest.json");
        if (File.Exists(manifest)) throw new IOException("Успешная ревизия уже существует.");
        using var data = new BinaryWriter(File.Open(Path.Combine(output, "geometry.bin"), FileMode.CreateNew));
        var context = new GeometryExporter(doc, output, original, data, selection, canceled, warnings, curveDetail);
        try {
            // The entire temporary view, visibility edits and transaction are rolled back.
            using var group = new TransactionGroup(doc, "XIVgate temporary export");
            if (group.Start() != TransactionStatus.Started) throw new InvalidOperationException("Невозможно начать временную транзакцию.");
            try {
                View3D view;
                using (var t = new Transaction(doc, "XIVgate temporary view")) {
                    t.Start();
                    var type = new FilteredElementCollector(doc).OfClass(typeof(ViewFamilyType)).Cast<ViewFamilyType>().First(v => v.ViewFamily == ViewFamily.ThreeDimensional);
                    view = View3D.CreateIsometric(doc, type.Id);
                    view.Name = "XIVgate_RBB_" + Guid.NewGuid().ToString("N");
                    // New views can inherit the project's default template,
                    // which may lock detail level, display and visibility.
                    // Detach only OUR temporary view; rollback preserves all
                    // existing project views, templates and type defaults.
                    view.ViewTemplateId = ElementId.InvalidElementId;
                    // Limit visibility before the first explicit regeneration. The exporter must
                    // still traverse containers to reach independently selected descendants.
                    view.IsolateElementsTemporary(context.isolation.OrderBy(id => id).Select(id => new ElementId(id)).ToArray());
                    doc.Regenerate();
                    if (!view.CanModifyDetailLevel()) throw new InvalidOperationException("Временный 3D-вид не позволяет задать детализацию после отключения шаблона.");
                    view.DetailLevel = detail.ToLowerInvariant() switch { "coarse" => ViewDetailLevel.Coarse, "fine" => ViewDetailLevel.Fine, _ => ViewDetailLevel.Medium };
                    view.DisplayStyle = DisplayStyle.Shading;
                    foreach (Category c in doc.Settings.Categories) {
                        if (c.CategoryType == CategoryType.Model && view.CanCategoryBeHidden(c.Id)) view.SetCategoryHidden(c.Id, false);
                    }
                    if (doc.IsWorkshared) foreach (Workset w in new FilteredWorksetCollector(doc).OfKind(WorksetKind.UserWorkset)) view.SetWorksetVisibility(w.Id, WorksetVisibility.Visible);
                    if (t.Commit() != TransactionStatus.Committed) throw new InvalidOperationException("Не удалось создать временный вид экспорта.");
                }
                using var exporter = new CustomExporter(doc, context) { IncludeGeometricObjects = false, ShouldStopOnError = true };
                exporter.Export(view);
                context.CompletePieces();
            } finally {
                if (group.GetStatus() == TransactionStatus.Started && group.RollBack() != TransactionStatus.RolledBack)
                    throw new InvalidOperationException("Не удалось откатить временный вид. Копия модели не будет сохранена.");
            }
            if (canceled()) throw new OperationCanceledException("Экспорт отменён пользователем.");
            foreach (long id in selection.Except(context.exported)) warnings.Add("Выбранный элемент не дал видимой геометрии (фаза, вариант, отсутствие сетки или неподдерживаемая связь): " + id);
            if (context.triangles == 0) throw new InvalidOperationException("Выбранные элементы не дали геометрии. Проверьте фазы, варианты и состав выбора.");
            data.Flush();
            long bytes = data.BaseStream.Position;
            // Close binary before making the terminal manifest visible to a consumer.
            data.Dispose();
            bool externalReferences;
            try { externalReferences = ExternalFileUtils.GetAllExternalFileReferences(doc).Count > 0; }
            catch (Exception ex) { externalReferences = true; warnings.Add("Невозможно подтвердить отсутствие внешних зависимостей для кэша: " + ex.Message); }
            var result = new { schema = 1, units = "metres", up = "Z", source, layout = "triangle_soup_float32_position_normal_uv_then_int64_material_per_triangle",
                cache_dependencies = context.cacheDependencies.Values.ToArray(), cache_reusable = !context.unresolvedTextures && !context.relocatedTextures && !externalReferences,
                summary = new { family_detail = detail, curve_detail = curveDetail, occurrences = context.occurrences.Count, prototypes = context.prototypes.Count, triangles = context.triangles, materials = context.materials.Count, bytes, visited_elements = context.visitedElements, material_callbacks = context.materialCallbacks, isolated_elements = context.isolation.Count },
                prototypes = context.prototypes, occurrences = context.occurrences, materials = context.materials, warnings };
            // Directory is a new revision and never reused; only the manifest is promoted last.
            string pending = manifest + ".pending";
            File.WriteAllText(pending, JsonSerializer.Serialize(result, Protocol.Json), new System.Text.UTF8Encoding(false));
            File.Move(pending, manifest);
        } finally {
            foreach (var piece in context.pieces.Values) { piece.Writer.Dispose(); piece.Stream.Dispose(); }
            context.spool.Dispose();
            try { File.Delete(Path.Combine(output, ".geometry-spool.pending")); }
            catch (IOException cleanupError) { warnings.Add("Не удалось удалить временный буфер: " + cleanupError.Message); }
        }
    }
    public bool Start() => true;
    public void Finish() { }
    public bool IsCanceled() => canceled();
    public RenderNodeAction OnViewBegin(ViewNode node) { node.LevelOfDetail = curveDetail; return RenderNodeAction.Proceed; }
    public void OnViewEnd(ElementId id) { }
    public RenderNodeAction OnElementBegin(ElementId id)
    {
        visitedElements++;
        var ancestor = elements.Count == 0 ? null : elements.Peek().Target;
        Piece? piece = null;
        long ownerId = selection.Contains(id.Value) ? id.Value : childOwners.TryGetValue(id.Value, out long mapped) ? mapped : -1;
        var e = ownerId == -1 ? null : doc.GetElement(new ElementId(ownerId));
        if (e != null && !pieces.TryGetValue(ownerId, out piece)) {
            var frame = Transform.Identity;
            if (e is FamilyInstance instance) frame = instance.GetTransform();
            else { var box = e.get_BoundingBox(null); if (box != null) frame.Origin = box.Transform.OfPoint((box.Min + box.Max) * 0.5); }
            piece = new Piece { Element = e, Transform = frame, ParentId = ancestor?.Element.Id.Value.ToString() };
            bool nativeEligible = false;
            try { nativeEligible = selection.Contains(e.Id.Value) && e is FamilyInstance nativeInstance && !nativeInstance.HasModifiedGeometry(); }
            catch { } // Missing proof leaves the existing raw geometry path intact.
            piece.Native = new NativeInstancePolicy(nativeEligible);
            piece.Writer = new BinaryWriter(piece.Stream);
            pieces.Add(ownerId, piece);
        }
        var target = piece ?? ancestor;
        target?.SourceIds.Add(id.Value.ToString());
        elements.Push(new Frame(id.Value, target));
        // Never skip an unselected container: explicitly selected descendants must still be reached.
        // Child meshes without their own selected ID belong to the selected parent assembly.
        return RenderNodeAction.Proceed;
    }
    public void OnElementEnd(ElementId id)
    {
        if (elements.Count == 0 || elements.Peek().Id != id.Value) throw new InvalidOperationException("Нарушен стек элементов CustomExporter.");
        var frame = elements.Pop();
        if (frame.Target != null) FlushPiece(frame.Target);
    }
    void FlushPiece(Piece p)
    {
        p.Writer.Flush();
        int count = checked((int)p.Stream.Length);
        if (count == 0) return;
        long offset = spool.Seek(0, SeekOrigin.End);
        spool.Write(p.Stream.GetBuffer(), 0, count);
        p.Segments.Add((offset, count));
        p.Stream.SetLength(0); p.Stream.Position = 0;
        p.Stream.Capacity = 0;
    }
    void CompletePieces()
    {
        foreach (var p in pieces.Values) FlushPiece(p);
        spool.Flush();
        foreach (var p in pieces.Values) CompletePiece(p);
    }
    void CompletePiece(Piece p)
    {
            p.Writer.Flush();
            if (p.Triangles == 0) return;
            long length = (long)p.Triangles * 104;
            if (length > int.MaxValue) throw new InvalidDataException("Один выбранный элемент содержит более 2 ГБ геометрии; выберите его составные части отдельно: " + p.Element.Id.Value);
            byte[] bytes = new byte[(int)length];
            int position = 0;
            foreach (var segment in p.Segments) {
                spool.Position = segment.Offset;
                Compat.ReadExactly(spool, bytes, position, segment.Bytes);
                position += segment.Bytes;
            }
            if (position != bytes.Length) throw new InvalidDataException("Нарушена длина буфера геометрии.");
            string hash = Compat.Hex(Compat.Sha256(bytes)).ToLowerInvariant();
            if (!hashes.TryGetValue(hash, out int prototype)) {
                prototype = prototypes.Count; hashes.Add(hash, prototype);
                long offset = binary.BaseStream.Position; binary.Write(bytes);
                prototypes.Add(new { id = prototype, offset, bytes = bytes.Length, triangles = p.Triangles, sha256 = hash });
            }
            var t = p.Transform; var e = p.Element;
            occurrences.Add(new { id = e.Id.Value.ToString(), unique_id = e.UniqueId, name = e.Name,
                category = e.Category?.Name ?? "", category_id = e.Category?.Id.Value.ToString() ?? "", workset = WorkerImplementation.Workset(e), workset_id = e.WorksetId.IntegerValue.ToString(),
                type_id = e.GetTypeId().Value.ToString(), type_name = doc.GetElement(e.GetTypeId())?.Name ?? "", family_name = FamilyName(e), parent_id = p.ParentId,
                native_instance_key = p.Native.Key, native_instance_safe = p.Native.Safe,
                selection_parent_ids = ownerAncestors.TryGetValue(e.Id.Value, out var selectedAncestors) ? selectedAncestors.OrderBy(id => id).Select(id => id.ToString()).ToArray() : Array.Empty<string>(),
                source_element_ids = p.SourceIds.OrderBy(x => x).ToArray(),
                decision = "include", prototype,
                transform = new[] { t.BasisX.X, t.BasisX.Y, t.BasisX.Z, t.BasisY.X, t.BasisY.Y, t.BasisY.Z, t.BasisZ.X, t.BasisZ.Y, t.BasisZ.Z, t.Origin.X * 0.3048, t.Origin.Y * 0.3048, t.Origin.Z * 0.3048 } });
            triangles += p.Triangles; exported.Add(e.Id.Value);
    }
    static string FamilyName(Element element)
    {
        try { if (element is FamilyInstance instance) { string? name = instance.Symbol?.Family?.Name; if (name != null) return name; } } catch { }
        try { return (element.Document.GetElement(element.GetTypeId()) as ElementType)?.FamilyName ?? ""; } catch { return ""; }
    }
    public RenderNodeAction OnInstanceBegin(InstanceNode node)
    {
        transforms.Push(transforms.Peek().Multiply(node.GetTransform()));
        Piece? owner = elements.Count > 0 ? elements.Peek().Target : null;
        instanceOwners.Push(owner);
        if (owner != null) {
            string key = "";
            try {
                var symbol = node.GetSymbolGeometryId();
                if (symbol != null && symbol.IsValidObject) key = symbol.AsUniqueIdentifier();
            } catch { } // Native identity is optional, never a reason to omit raw geometry.
            if (owner.Native.EnterInstance(key, owner.Triangles > 0)) {
                // Adopt before writing any vertex. Local = nativeRoot^-1 * worldStack * point;
                // occurrence = nativeRoot, so world geometry remains algebraically unchanged.
                owner.Transform = transforms.Peek();
            }
        }
        return RenderNodeAction.Proceed;
    }
    public void OnInstanceEnd(InstanceNode node)
    {
        if (instanceOwners.Count == 0) throw new InvalidOperationException("Нарушен стек владельцев native instance.");
        instanceOwners.Pop()?.Native.LeaveInstance();
        transforms.Pop();
    }
    public RenderNodeAction OnLinkBegin(LinkNode node) { warnings.Add("Связанный документ пропущен: " + node.GetDocument()?.Title); return RenderNodeAction.Skip; }
    public void OnLinkEnd(LinkNode node) { }
    public RenderNodeAction OnFaceBegin(FaceNode node) => RenderNodeAction.Proceed;
    public void OnFaceEnd(FaceNode node) { }
    public void OnLight(LightNode node) { }
    public void OnRPC(RPCNode node) { warnings.Add("RPC-геометрия не поддерживается; замените её сеткой в исходной модели."); }
    public void OnPolymesh(PolymeshTopology node)
    {
        if (elements.Count == 0 || elements.Peek().Target is not Piece p) return;
        var points = node.GetPoints(); var normals = node.GetNormals(); var uvs = node.GetUVs(); var facets = node.GetFacets();
        p.Native.Polymesh(facets.Count > 0);
        var map = p.Transform.Inverse.Multiply(transforms.Peek());
        var inverse = map.Inverse;
        int face = 0;
        foreach (var f in facets) {
            if (canceled()) throw new OperationCanceledException("Экспорт отменён.");
            int[] indices = { f.V1, f.V2, f.V3 };
            if (map.Determinant < 0) (indices[1], indices[2]) = (indices[2], indices[1]);
            var geometric = (points[f.V2] - points[f.V1]).CrossProduct(points[f.V3] - points[f.V1]);
            foreach (int i in indices) {
                XYZ v = map.OfPoint(points[i]);
                XYZ n = normals.Count == 0 ? geometric : node.DistributionOfNormals switch {
                    DistributionOfNormals.AtEachPoint => normals[i], DistributionOfNormals.OnEachFacet => normals[face], _ => normals[0] };
                // Inverse transpose preserves normals under mirrored/non-uniform coordinate maps.
                var normal = new XYZ(inverse.BasisX.DotProduct(n), inverse.BasisY.DotProduct(n), inverse.BasisZ.DotProduct(n));
                normal = normal.GetLength() > 1e-15 ? normal.Normalize() : XYZ.BasisZ;
                UV uv = uvs.Count > i ? uvs[i] : new UV(0, 0);
                foreach (double c in new[] { v.X * 0.3048, v.Y * 0.3048, v.Z * 0.3048, normal.X, normal.Y, normal.Z, uv.U, uv.V }) {
                    if (!Compat.Finite(c) || Math.Abs(c) > float.MaxValue) throw new InvalidDataException("Некорректная координата сетки элемента " + p.Element.Id.Value);
                    p.Writer.Write(GeometryPrecision.ExportFloat(c));
                }
            }
            p.Writer.Write(material); p.Triangles++; face++;
            if (p.Stream.Length >= 4 * 1024 * 1024) FlushPiece(p);
        }
    }
    public void OnMaterial(MaterialNode node)
    {
        materialCallbacks++;
        long sourceMaterial = node.MaterialId.Value;
        var color = node.Color;
        var viewKey = (sourceMaterial, (color.Red << 16) | (color.Green << 8) | color.Blue, (double)node.Transparency, (double)node.Smoothness);
        if (sourceMaterial > 0 && viewMaterials.TryGetValue(viewKey, out material)) return;
        var m = doc.GetElement(node.MaterialId) as Material;
        var props = new SortedDictionary<string, object>(StringComparer.Ordinal);
        var bitmapSizesFeet = new SortedDictionary<string, double>(StringComparer.Ordinal);
        int assetWarningsBefore = warnings.Count;
        try { var appearance = node.GetAppearance(); if (appearance != null) ReadAsset(appearance, "", props, bitmapSizesFeet, 0); } catch (Exception e) { unresolvedTextures = true; warnings.Add("Материал " + sourceMaterial + ": " + e.Message); }
        double[] rgb = { color.Red / 255.0, color.Green / 255.0, color.Blue / 255.0 };
        // Count raw references BEFORE lookup/copy: a missing bitmap is still UV-sensitive.
        // Unreadable appearance metadata also cannot prove that a material is untextured.
        bool uvSensitive = warnings.Count > assetWarningsBefore || props.Any(property => property.Value is string path && TextureProperty.IsBitmap(property.Key, path));
        string signature = JsonSerializer.Serialize(new { sourceMaterial, rgb, transparency = node.Transparency, smoothness = node.Smoothness, props, bitmapSizesFeet, uv_sensitive = uvSensitive });
        if (materialSignatures.TryGetValue(signature, out material)) return;
        material = materials.Count; materialSignatures.Add(signature, material);
        if (m != null && sourceMaterial > 0 && m.AppearanceAssetId != ElementId.InvalidElementId
                && warnings.Count == assetWarningsBefore && props.Count > 0)
            viewMaterials[viewKey] = material;
        var textures = new SortedDictionary<string, string>(StringComparer.Ordinal);
        foreach (var property in props) {
            if (property.Value is not string path || !TextureProperty.IsBitmap(property.Key, path)) continue;
            try {
                string? copied = CopyTexture(path);
                if (copied != null) textures[property.Key] = copied;
            } catch (Exception e) when (e is IOException || e is UnauthorizedAccessException || e is ArgumentException || e is NotSupportedException) {
                unresolvedTextures = true;
                warnings.Add("Не удалось разрешить текстуру " + path + ": " + e.Message);
            }
        }
        var baseTexture = textures.FirstOrDefault(p => p.Key.Contains("diffuse", StringComparison.OrdinalIgnoreCase) || p.Key.Contains("albedo", StringComparison.OrdinalIgnoreCase) || p.Key.Contains("concrete_color", StringComparison.OrdinalIgnoreCase) || p.Key.StartsWith("hardwood_color/", StringComparison.OrdinalIgnoreCase));
        if (baseTexture.Value == null && textures.Count == 1 && !textures.First().Key.Contains("pattern", StringComparison.OrdinalIgnoreCase) && !textures.First().Key.EndsWith("_def_map", StringComparison.OrdinalIgnoreCase) && !new[] { "bump", "normal", "roughness", "cutout", "opacity" }.Any(k => textures.First().Key.Contains(k, StringComparison.OrdinalIgnoreCase))) baseTexture = textures.First();
        materials[material] = new { id = material, source_material_id = sourceMaterial.ToString(), name = m?.Name ?? "Default", color = rgb,
            transparency = node.Transparency, smoothness = node.Smoothness, properties = props, textures, base_texture = baseTexture.Value,
            base_texture_property = baseTexture.Key, bitmap_sizes_ft = bitmapSizesFeet, uv_sensitive = uvSensitive,
            signature_sha256 = Compat.Hex(Compat.Sha256(System.Text.Encoding.UTF8.GetBytes(signature))).ToLowerInvariant() };
    }
    static IEnumerable<string> MaterialRoots(string root)
    {
        yield return Path.Combine(root, "Textures");
        string[] versions;
        try { versions = Directory.GetDirectories(root); }
        catch (Exception e) when (e is IOException || e is UnauthorizedAccessException) { yield break; }
        foreach (string version in versions)
            if (int.TryParse(Path.GetFileName(version), out _))
                yield return Path.Combine(version, "assetlibrary_base.fbm");
    }

    TextureLookup CreateTextureLookup()
    {
        var libraryRoots = new[] { Environment.SpecialFolder.CommonProgramFiles, Environment.SpecialFolder.CommonProgramFilesX86 }
            .Select(folder => Environment.GetFolderPath(folder)).Where(path => path.Length > 0)
            .Select(path => Path.Combine(path, "Autodesk Shared", "Materials"))
            .SelectMany(MaterialRoots);
        string roaming = Environment.GetFolderPath(Environment.SpecialFolder.ApplicationData);
        string[] additionalRoots = Array.Empty<string>();
        if (roaming.Length > 0) {
            string ini = Path.Combine(roaming, "Autodesk", "Revit", doc.Application.VersionName, "Revit.ini");
            using var process = System.Diagnostics.Process.GetCurrentProcess();
            string applicationFolder = Path.GetDirectoryName(process.MainModule?.FileName) ?? AppDomain.CurrentDomain.BaseDirectory;
            additionalRoots = TextureLookup.ReadRenderRoots(ini, applicationFolder);
        }
        return new TextureLookup(sourceDirectory, libraryRoots, additionalRoots);
    }

    string? CopyTexture(string raw)
    {
        if (textureCache.TryGetValue(raw, out var cached)) return cached;
        string source = Environment.ExpandEnvironmentVariables(raw.Split('|')[0].Trim());
        if (string.IsNullOrWhiteSpace(source)) { textureCache[raw] = null; return null; }
        textureLookup ??= CreateTextureLookup();
        string? found = textureLookup.Resolve(source, out var match);
        if (found == null) {
            unresolvedTextures = true;
            warnings.Add((match switch {
                TextureLookup.Match.Ambiguous => "Неоднозначный путь к текстуре; укажите исходный файл: ",
                TextureLookup.Match.SearchIncomplete => "Поиск текстуры прерван из-за ограничения обхода или ошибки доступа; укажите исходный файл: ",
                TextureLookup.Match.Network => "Сетевая текстура не скопирована: ",
                _ => "Текстура не найдена: ",
            }) + raw);
            textureCache[raw] = null;
            return null;
        }
        // A newly added candidate or a change to Revit.ini can change a relocated match.
        // The persistent export cache only validates the files copied on the previous run.
        relocatedTextures |= match == TextureLookup.Match.Relocated;
        try {
            using var input = new FileStream(found, FileMode.Open, FileAccess.Read, FileShare.Read);
            string hash = Compat.Hex(Compat.Sha256(input)).ToLowerInvariant(); input.Position = 0;
            long size = input.Length;
            string name = hash + Path.GetExtension(found).ToLowerInvariant();
            string folder = Path.Combine(output, "textures"); Directory.CreateDirectory(folder);
            string dest = Path.Combine(folder, name);
            if (!File.Exists(dest)) { using var copy = new FileStream(dest, FileMode.CreateNew, FileAccess.Write); input.CopyTo(copy); }
            string dependencyPath = Path.GetFullPath(found);
            if (cacheDependencies.TryGetValue(dependencyPath, out var previous) && previous.sha256 != hash) {
                unresolvedTextures = true; warnings.Add("Текстура изменилась во время экспорта; повторное использование кэша отключено: " + dependencyPath);
            }
            cacheDependencies[dependencyPath] = new CacheDependency(dependencyPath, hash, size);
            string relative = "textures/" + name; textureCache[raw] = relative; return relative;
        } catch (Exception e) { unresolvedTextures = true; warnings.Add("Не удалось скопировать текстуру " + raw + ": " + e.Message); textureCache[raw] = null; return null; }
    }
    void ReadAsset(Asset asset, string prefix, SortedDictionary<string, object> props, SortedDictionary<string, double> bitmapSizesFeet, int depth)
    {
        if (depth > 8) { unresolvedTextures = true; warnings.Add("Глубина описания материала ограничена: " + prefix); return; }
        for (int i = 0; i < asset.Size; i++) {
            var p = asset[i]; string key = prefix + p.Name;
            try {
                if (p is AssetPropertyString s) props[key] = s.Value;
                else if (p is AssetPropertyDouble d) props[key] = d.Value;
                else if (p is AssetPropertyDistance distance) {
                    props[key] = distance.Value;
                    if (p.Name == UnifiedBitmap.TextureRealWorldScaleX || p.Name == UnifiedBitmap.TextureRealWorldScaleY) {
                        // Asset distances carry their own units; mesh UV lengths use internal feet.
                        double feet = UnitUtils.ConvertToInternalUnits(distance.Value, distance.GetUnitTypeId());
                        if (Compat.Finite(feet) && feet > 0) bitmapSizesFeet[key] = feet;
                    }
                }
                else if (p is AssetPropertyDoubleArray4d a) props[key] = a.GetValueAsDoubles().ToArray();
                else if (p is AssetPropertyBoolean b) props[key] = b.Value;
                else if (p is AssetPropertyInteger integer) props[key] = integer.Value;
                for (int j = 0; j < p.NumberOfConnectedProperties; j++) if (p.GetConnectedProperty(j) is Asset child) ReadAsset(child, key + "/" + j + "/", props, bitmapSizesFeet, depth + 1);
            } catch (Exception e) { unresolvedTextures = true; warnings.Add("Свойство материала " + key + ": " + e.Message); }
        }
    }
}
