"""Signal port assignments for the shared and private WebRTC render streams."""

SPECTATOR_SIGNAL_PORTS = (49020, 49030, 49040)
DRIVER_SIGNAL_PORTS = {"driver": 49050, "rtg_driver": 49060, "sts_driver": 49070}
ROLE_SIGNAL_PORTS = SPECTATOR_SIGNAL_PORTS + tuple(DRIVER_SIGNAL_PORTS.values())


def configure_spectator(settings=None):
    if settings is None:
        import carb.settings
        settings = carb.settings.get_settings()
    base='/exts/omni.kit.livestream.app'
    settings.set(base+'/primaryStream/allowDynamicResize',False)
    for index, port in enumerate(SPECTATOR_SIGNAL_PORTS):
        for key,value in {'signalPort':port,'streamPort':48000+index*2,'targetFps':30,'allowDynamicResize':False}.items():
            settings.set(base+f'/spectatorStream/{index}/'+key,value)
        settings.set(base+f'/spectatorStream/{index}/streamType','webrtc')
