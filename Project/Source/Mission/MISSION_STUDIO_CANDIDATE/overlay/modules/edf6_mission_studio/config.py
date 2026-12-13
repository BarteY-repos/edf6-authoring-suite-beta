def can_build(env, platform):
    return not env["disable_3d"]


def configure(env):
    pass


def get_doc_classes():
    return ['EDF6MissionProject3D', 'EDF6MissionPlayerStart3D', 'EDF6MissionRoute3D', 'EDF6MissionRoutePoint3D', 'EDF6MissionArea3D', 'EDF6MissionRMPASpawnPoint3D', 'EDF6MissionMapObjectReference3D', 'EDF6MissionEntity3D', 'EDF6MissionEvent', 'EDF6MissionEventRegistration', 'EDF6MissionFactor', 'EDF6MissionAction']


def get_doc_path():
    return "doc_classes"
