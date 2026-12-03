"""Signal port assignments for the shared and private WebRTC render streams."""

SPECTATOR_SIGNAL_PORTS = (49020, 49030, 49040)
SPECTATOR_TARGET_FPS = 30
DRIVER_SIGNAL_PORTS = {"driver": 49050, "rtg_driver": 49060, "sts_driver": 49070, "rtg06_driver": 49080}
ROLE_SIGNAL_PORTS = SPECTATOR_SIGNAL_PORTS + tuple(DRIVER_SIGNAL_PORTS.values())
LIVESTREAM_SETTINGS = "/exts/omni.kit.livestream.app"


def configure_spectator(settings=None):
    if settings is None:
        import carb.settings
        settings = carb.settings.get_settings()
    base = LIVESTREAM_SETTINGS
    settings.set(base+'/primaryStream/allowDynamicResize',False)
    for index, port in enumerate(SPECTATOR_SIGNAL_PORTS):
        for key,value in {'signalPort':port,'streamPort':48000+index*2,'targetFps':SPECTATOR_TARGET_FPS,'allowDynamicResize':False}.items():
            settings.set(base+f'/spectatorStream/{index}/'+key,value)
        settings.set(base+f'/spectatorStream/{index}/streamType','webrtc')


def spectator_stream_profile(index, settings=None):
    """Describe the fixed server profile used during WebRTC connection."""
    profile = {"targetFps": SPECTATOR_TARGET_FPS}
    if settings is None:
        try:
            import carb.settings
        except ImportError:
            return profile
        settings = carb.settings.get_settings()
    base = f"{LIVESTREAM_SETTINGS}/spectatorStream/{index}"
    profile["targetFps"] = settings.get(base + "/targetFps") or SPECTATOR_TARGET_FPS
    width = settings.get(base + "/width")
    height = settings.get(base + "/height")
    if width and height:
        profile.update(width=width, height=height)
    return profile
