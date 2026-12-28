"""Per-vehicle OTK plate lettering. Only individual glyphs are cached."""
from functools import lru_cache
import os
import re
from unicodedata import normalize

from pxr import Gf, Sdf, UsdGeom, UsdShade


_PROVINCES = '京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼'
_PLATE = re.compile(r'['+_PROVINCES+r'][A-Z][A-Z0-9]{4,5}[A-Z0-9挂]')
# One millimetre proud of the grille's yellow plate, in the cab's own frame.
_X, _Z = 8.633, .68
_WIDTH, _HEIGHT = .396, .102


def _windows_bitmap(char):
    # Windows Kit has no Pillow. Get one TrueType glyph at a time.
    import ctypes as ct
    from ctypes import wintypes as wt
    gdi = ct.WinDLL("gdi32")
    gdi.CreateCompatibleDC.argtypes = (wt.HDC,)
    gdi.CreateCompatibleDC.restype = wt.HDC
    gdi.CreateFontW.argtypes = (ct.c_int,)*5 + (wt.DWORD,)*8 + (wt.LPCWSTR,)
    gdi.CreateFontW.restype = wt.HFONT
    gdi.SelectObject.argtypes = (wt.HDC,wt.HANDLE)
    gdi.SelectObject.restype = wt.HANDLE
    gdi.DeleteObject.argtypes = (wt.HANDLE,)
    gdi.DeleteDC.argtypes = (wt.HDC,)
    gdi.GetGlyphIndicesW.argtypes = (wt.HDC,wt.LPCWSTR,ct.c_int,ct.c_void_p,wt.DWORD)
    gdi.GetGlyphIndicesW.restype = wt.DWORD
    gdi.GetGlyphOutlineW.argtypes = (wt.HDC,wt.UINT,wt.UINT,ct.c_void_p,wt.DWORD,ct.c_void_p,ct.c_void_p)
    gdi.GetGlyphOutlineW.restype = wt.DWORD
    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        return
    font = gdi.CreateFontW(-60,0,0,0,700,0,0,0,1,7,0,4,0,'Microsoft YaHei' if not char.isascii() else 'Arial')
    previous = gdi.SelectObject(dc,font) if font else None
    try:
        if not previous:
            return
        code = wt.WORD(0xffff)
        gdi.GetGlyphIndicesW(dc,char,1,ct.byref(code),1)
        if code.value == 0xffff:
            return
        # MAT2 is four 16.16 fixed-point values. GLYPHMETRICS starts with
        # the black-box width and height and ends with origin and advance.
        matrix = (wt.DWORD*4)(65536,0,0,65536)
        metrics = (wt.DWORD*5)()
        # GGO_GRAY8_BITMAP yields one byte per pixel with coverage 0..64.
        def glyph(size=0, buffer=None):
            return gdi.GetGlyphOutlineW(dc,ord(char),6,metrics,size,buffer,matrix)
        size = glyph()
        w,h = metrics[:2]
        pitch = (w+3)&~3
        if not 0<w<=128 or not 0<h<=128 or size!=pitch*h:
            return
        data = (ct.c_ubyte*size)()
        if glyph(size,data)!=size:
            return
        return [data[y*pitch:y*pitch+w] for y in range(h)]
    finally:
        if previous:
            gdi.SelectObject(dc,previous)
        if font:
            gdi.DeleteObject(font)
        gdi.DeleteDC(dc)


def _bitmap(char):
    if os.name == 'nt':
        try:
            rows = _windows_bitmap(char)
            if rows:
                return rows
        except (OSError, AttributeError):
            pass
    # Optional fallback for non-Kit preview tools. If no CJK font is
    # installed, leave the plate blank instead of printing a partial number.
    try:
        from PIL import ImageFont
    except ImportError:
        return
    for face in ('msyhbd.ttc', 'NotoSansCJK-Bold.ttc', 'simhei.ttf'):
        try:
            mask = ImageFont.truetype(face,60).getmask(char,mode='1')
        except OSError:
            continue
        w,h = mask.size
        if w and h:
            pixels = bytes(mask)
            return [pixels[y*w:(y+1)*w] for y in range(h)]


@lru_cache(maxsize=96)
def _glyph(char):
    """Coalesce identical horizontal spans into unit-height glyph rectangles."""
    rows = _bitmap(char)
    if not rows:
        return ()
    spans = {}
    rects = []
    for y,row in enumerate([*rows, ()]):
        ink = bytes(value >= 30 for value in row)
        runs = {match.span() for match in re.finditer(b'\x01+', ink)}
        for x0,x1 in spans.keys()-runs:
            rects.append((x0,spans.pop((x0,x1)),x1,y))
        for run in runs:
            spans.setdefault(run,y)
    if not rects:
        return ()
    left = min(x0 for x0,_,_,_ in rects)
    top = min(y0 for _,y0,_,_ in rects)
    width = max(x1 for _,_,x1,_ in rects)-left
    height = max(y1 for _,_,_,y1 in rects)-top
    return tuple(((x0-left)/width,(y0-top)/height,(x1-left)/width,(y1-top)/height)
                 for x0,y0,x1,y1 in rects)


def add_plate(stage, path, name):
    """Build front-facing +X ink only. Use the caller's session edit target."""
    if not isinstance(name,str):
        return
    number = re.sub(r'[\s·.-]', '', normalize('NFKC',name).upper())
    if not _PLATE.fullmatch(number):
        return
    points = []

    def quad(y0,z0,y1,z1):
        points.extend([(_X,y0,z0),(_X,y1,z0),(_X,y1,z1),(_X,y0,z1)])

    # Read left-to-right along +Y when looking at the front of the truck.
    gap, separator = .007, .022
    cell = (_WIDTH-(len(number)-2)*gap-separator)/(len(number)+.16)
    y = -_WIDTH/2
    for i,char in enumerate(number):
        glyph = _glyph(char)
        if not glyph:
            return
        advance = cell*1.16 if i==0 else cell
        width = advance*(.67 if char=='1' else 1.)
        left = y+(advance-width)/2
        for u0,v0,u1,v1 in glyph:
            quad(left+width*u0,_Z+_HEIGHT*(.5-v1),left+width*u1,_Z+_HEIGHT*(.5-v0))
        y += advance
        if i==1:
            mid = y+separator/2
            quad(mid-.004,_Z-.005,mid+.004,_Z+.005)
            y += separator
        else:
            y += gap

    mesh = UsdGeom.Mesh.Define(stage,path)
    mesh.CreatePointsAttr(points)
    mesh.CreateExtentAttr(UsdGeom.PointBased.ComputeExtent(mesh.GetPointsAttr().Get()))
    mesh.CreateFaceVertexCountsAttr([4]*(len(points)//4))
    mesh.CreateFaceVertexIndicesAttr(list(range(len(points))))
    mesh.CreateSubdivisionSchemeAttr('none')
    mesh.CreateDoubleSidedAttr(True)
    mesh.CreateDisplayColorPrimvar(UsdGeom.Tokens.uniform).Set([Gf.Vec3f(.025,.028,.033)]*(len(points)//4))
    mat = UsdShade.Material.Define(stage,mesh.GetPath().AppendChild('Ink'))
    shader = UsdShade.Shader.Define(stage,mat.GetPath().AppendChild('Surface'))
    shader.CreateIdAttr('UsdPreviewSurface')
    shader.CreateInput('diffuseColor',Sdf.ValueTypeNames.Color3f).Set(Gf.Vec3f(.002,.003,.004))
    shader.CreateInput('roughness',Sdf.ValueTypeNames.Float).Set(.88)
    mat.CreateSurfaceOutput().ConnectToSource(shader.CreateOutput('surface',Sdf.ValueTypeNames.Token))
    UsdShade.MaterialBindingAPI.Apply(mesh.GetPrim()).Bind(mat)
    return mesh
