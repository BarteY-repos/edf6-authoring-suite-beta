#pragma once

// Native EDF6 weather call signatures (Megawiki: kh-edf6-weather-effect-calls).
// Keep creation, import and compilation on the same contract.
namespace EDF6MissionWeatherPolicy {

template <typename Name>
constexpr int arity(const Name &name) {
    if (name == "SceneEffect_Snow" || name == "SceneEffect_Fog") return 4;
    if (name == "SceneEffect_Rain" || name == "SceneEffect_FugitiveDust") return 6;
    return 0;
}

} // namespace EDF6MissionWeatherPolicy
