"""Author animation defaults directly in their owning USD layer."""

from pxr import Sdf


def attribute_spec(layer, path, value_type, variability=Sdf.VariabilityVarying, custom=False):
    spec = layer.GetAttributeAtPath(path)
    if spec is None:
        prim = Sdf.CreatePrimInLayer(layer, path.GetPrimPath())
        spec = Sdf.AttributeSpec(prim, path.name, value_type, variability, custom)
    return spec
