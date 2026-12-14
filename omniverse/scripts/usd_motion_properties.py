"""Author animation defaults directly in their owning USD layer."""

from pxr import Kind, Sdf, Usd, UsdGeom


def attribute_spec(layer, path, value_type, variability=Sdf.VariabilityVarying, custom=False):
    spec = layer.GetAttributeAtPath(path)
    if spec is None:
        prim = Sdf.CreatePrimInLayer(layer, path.GetPrimPath())
        spec = Sdf.AttributeSpec(prim, path.name, value_type, variability, custom)
    return spec


def create_focus_bounds(prim, extent):
    """Keep a logical device frameable after its surfaces move into a shared fleet draw."""
    Usd.ModelAPI(prim).SetKind(Kind.Tokens.component)
    UsdGeom.ModelAPI(prim).SetExtentsHint(extent)
    # The survey root is not a USD model hierarchy, so BBoxCache may skip
    # model hints. Two unconnected CAD-bound vertices supply the same native
    # bound to all camera and selection queries without rendering a surface.
    bounds = UsdGeom.Mesh.Define(prim.GetStage(), prim.GetPath().AppendChild('SelectionBounds'))
    bounds.CreatePointsAttr(extent)
    bounds.CreateFaceVertexCountsAttr([])
    bounds.CreateFaceVertexIndicesAttr([])
    bounds.CreateSubdivisionSchemeAttr(UsdGeom.Tokens.none)
    bounds.CreateExtentAttr(extent)
