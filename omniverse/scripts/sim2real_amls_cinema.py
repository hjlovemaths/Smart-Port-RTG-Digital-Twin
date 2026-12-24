"""Frame the current AMLS pick or placement without changing the exercise pose."""

from pxr import Gf, UsdLux

from rtg_product_catalog import DEVICES
from rtg_product_model import MOUNTS
from sim2real_cinema import Shot, product_optics


def shot(feed, scene, path, *, yard):
    camera = feed._camera
    mount = next(d['location'] for d in DEVICES if d['id'] == camera)
    eye, _ = product_optics(scene.stage, camera, scene.half)
    x, y, z = eye
    _, cy, height, _ = scene.pose
    fill = UsdLux.SphereLight.Define(scene.stage, path + '/Inspection')
    fill.CreateRadiusAttr(.1)
    if camera == 'C3':
        # Approach along the open span below the girders and above the stacks.
        wide = (x - 4., cy - 23., 8.3)
        # Include the hoist below C3 even on a first-tier pickup.
        distance = max(6.5, .95 * (z - height - 1.))
        medium = (x - 1.5, cy - distance, z - .64 * distance)
        subject = (x, cy, height + 1.)
        fill.CreateIntensityAttr(12500.)
        fill.AddTranslateOp().Set(Gf.Vec3d(x + .35, y - .4, z - .6))
    else:
        side = 1 if MOUNTS[camera].point[0] > 0 else -1
        end = 1 if MOUNTS[camera].point[1] > 0 else -1
        fill.CreateIntensityAttr(7600.)
        fill.AddTranslateOp().Set(Gf.Vec3d(x + side * .36, y + end * .32, z - .36))
        if yard:
            # Approach over the neighbouring row, staying inside the working bay.
            # On replay at first-tier contact the lens is below the next
            # row's roof. Increase the elevation as the spreader descends.
            low = max(0., min(1., (4.1 - z) / 1.3))
            wide = (x + side * 33., y - end * (1. if scene.half < 4. else 0.), z + 44. + 18. * low)
            medium = (x + side * 1.55, y - end * .05, z + 2.1 + 1.2 * low)
        else:
            # Stay inside the truck lane at the rear corner of a long box.
            dx = -2.5 if camera == 'C6' and scene.half > 4. else side * .45
            wide = (x + dx, cy + end * 46., 32.)
            medium = (x + side * .52, y + end * 2.4, z + 1.15)
        subject = (x - side * .30, y - end * .05, z - 1.1)
    return Shot(feed=feed, wide=wide, target=(0., cy, 12. if camera == 'C3' else 10.5), medium=medium,
                subject=subject, mount=mount, half=scene.half, installed=True,
                fov=96. if camera == 'C3' else 62., frame_both=yard or camera == 'C3')
