"""Relocate texture assets in already-generated RTG layers to the bundled texture folder."""

from argparse import ArgumentParser
from pathlib import Path

from pxr import Sdf


FILENAMES = ("Waigaoqiao_YardRTGs.usdc", "Waigaoqiao_YardRTG_Operating.usdc")


def repair_rtg_textures(folder, *, write=False):
    """Validate both layers and their bundled files before saving any path changes."""
    edits = []
    for filename in FILENAMES:
        layer_file = (folder / filename).resolve()
        layer = Sdf.Layer.FindOrOpen(str(layer_file))
        if not layer:
            raise FileNotFoundError(layer_file)
        pending = []

        def check(path):
            attr = layer.GetAttributeAtPath(path)
            if not attr or attr.typeName != Sdf.ValueTypeNames.Asset:
                return
            value = attr.default
            if not isinstance(value, Sdf.AssetPath) or not value.path:
                return
            if (folder / value.path).is_file():
                return
            asset_name = Path(value.path).name
            target = folder / "textures" / asset_name
            if not target.is_file():
                raise FileNotFoundError(f"{filename} {path} uses missing asset {value.path}")
            pending.append((attr, f"textures/{asset_name}"))

        layer.Traverse(Sdf.Path.absoluteRootPath, check)
        edits.append((layer, pending))

    for layer, pending in edits:
        print(f"{Path(layer.realPath).name}: {len(pending)} asset paths to relocate")
        if write and pending:
            with Sdf.ChangeBlock():
                for attr, value in pending:
                    attr.default = Sdf.AssetPath(value)
            layer.Save()
    return sum(len(pending) for _, pending in edits)


if __name__ == "__main__":
    import sys

    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--folder", type=Path, default=Path("outputs/waigaoqiao_blender"))
    parser.add_argument("--apply", action="store_true")
    # Blender passes script arguments after its own '--' delimiter.
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else None)
    repair_rtg_textures(args.folder, write=args.apply)
