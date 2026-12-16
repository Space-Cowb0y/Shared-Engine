// Runtime-loaded IL2CPP symbol catalog (replaces compile-time generated symbols).
// Populated once at startup from `symbols.json` + `profile.json` before SharedEngineStart.
#pragma once

#include <array>
#include <cstdint>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace shared_engine::symbols {

#define SHARED_ENGINE_STRING_SYMBOLS(X) \
    X(Compositor_BusField) \
    X(Compositor_RegistryField) \
    X(Network_BaseServiceClass) \
    X(Network_BaseServiceBusField) \
    X(Network_ConnectionClass) \
    X(Network_ConnectionBusField) \
    X(Network_ProofClass) \
    X(Network_ProofBusField) \
    X(Network_StatsOuterClass) \
    X(Network_StatsInnerField) \
    X(Network_StatsInnerClass) \
    X(Network_StatsInnerBusField) \
    X(Network_ConfigClass) \
    X(Network_ConfigBusField) \
    X(Network_AccountApiClass) \
    X(Network_AccountApiBusField) \
    X(Session_SecondaryConnectionClass) \
    X(Session_SecondaryConnectionBusField) \
    X(Session_ChatServiceClass) \
    X(Session_ChatServiceBusField) \
    X(Session_ChatCredentialsProviderClass) \
    X(Session_ChatConnectionClass) \
    X(Session_LoadingScreenProgressField) \
    X(Session_PrimaryUiTagNamespace) \
    X(Session_PrimaryUiTagClass) \
    X(Session_PrimaryUiTagMethod) \
    X(Bus_Class) \
    X(Bus_ResumeMethod) \
    X(Bus_FallbackClass) \
    X(Ui_LayerServiceClass) \
    X(Ui_LayerServiceBusField) \
    X(Ui_ThemeServiceClass) \
    X(Ui_ThemeServiceBusField) \
    X(Ui_ScreenServiceClass) \
    X(Ui_ScreenServiceBusField) \
    X(Ui_TooltipServiceClass) \
    X(Ui_TooltipServiceBusField) \
    X(Ui_ViewHubBaseClass) \
    X(Ui_ViewHubClass) \
    X(Ui_ViewHubBusField) \
    X(Ui_ViewLoaderHubField) \
    X(Ui_ViewLoaderIdField) \
    X(Ui_ViewLoaderPopupLayerField) \
    X(Ui_ViewLayerBackingField) \
    X(Ui_ViewBusGetterMethod) \
    X(Ui_LayerListField) \
    X(Ui_LayerOrderField) \
    X(Ui_LayerNameField) \
    X(Ui_WidgetsManagerClass) \
    X(Ui_WidgetsManagerBackingField) \
    X(Ui_WidgetsRootElementField) \
    X(Ui_MapUiClass) \
    X(Ui_MapUiElementField) \
    X(Ui_MapUiDragElementField) \
    X(Ui_WindowTitleServiceClass) \
    X(Ui_WindowTitleServiceBusField) \
    X(Ui_VisualElementTrackerClass) \
    X(Ui_VisualElementTrackerActiveField) \
    X(World_CameraControllerClass) \
    X(World_CameraControllerBusField) \
    X(World_CameraServiceClass) \
    X(World_CameraServiceBackingField) \
    X(World_CameraDragClass) \
    X(World_CameraDragBackingField) \
    X(World_MapLoaderClass) \
    X(World_MapLoaderBusField) \
    X(World_MapLoaderRenderField) \
    X(World_MapLoaderTilesParentBackingField) \
    X(World_InteractiveCellsBusField) \
    X(World_CursorServiceClass) \
    X(World_CursorServiceBusField) \
    X(World_InteractionServiceClass) \
    X(World_InteractionServiceBusField) \
    X(World_MaskServiceClass) \
    X(World_MaskServiceBusField) \
    X(World_FrustumServiceClass) \
    X(World_FrustumServiceBusField) \
    X(World_FrustumArrowField) \
    X(World_FrustumColliderField) \
    X(World_MapTransitionClass) \
    X(World_MapTransitionCameraField) \
    X(World_MapTransitionObjectField) \
    X(World_MapRendererClass) \
    X(World_MapRendererCurrentMapField) \
    X(World_MapRendererPreviousMapField) \
    X(World_MapRendererStagingField) \
    X(World_MapRendererApplyGlobalsMethod) \
    X(World_StagingServiceClass) \
    X(World_StagingManagerBackingField) \
    X(World_MapDataClass) \
    X(World_MapDataIdField) \
    X(World_MapDataWindDictField) \
    X(World_MapDataWaveDictField) \
    X(World_MapDataNoiseTextureField) \
    X(World_MapDataPostProcessField) \
    X(World_PreviousMapDataClass) \
    X(World_PreviousMapDataIdField) \
    X(World_PreviousMapDataTexturesField) \
    X(World_AssetBundleCacheClass) \
    X(World_AssetBundleCacheDictField) \
    X(World_AnimatedAssetCacheClass) \
    X(World_MapVfxBusField) \
    X(World_MapVfxObjectField) \
    X(Fight_PreviewServiceClass) \
    X(Fight_PreviewServiceBusField) \
    X(Fight_PlacementNetClass) \
    X(Fight_PlacementNetServiceField) \
    X(Fight_PlacementServiceClass) \
    X(Fight_PlacementServiceBusField) \
    X(Fight_TurnServiceClass) \
    X(Fight_TurnServiceBusField) \
    X(Fight_ReconnectServiceClass) \
    X(Fight_ReconnectServiceBusField) \
    X(Fight_CellSelectionClass) \
    X(Fight_CellSelectionRendererField) \
    X(Fight_CreatureModeServiceClass) \
    X(Fight_TooltipBannerServiceClass) \
    X(Fight_TooltipBuilderServiceClass) \
    X(Entities_IconServiceClass) \
    X(Entities_IconServiceBusField) \
    X(Entities_IconServiceObjectField) \
    X(Entities_IconServicePoolField) \
    X(Entities_IconServiceDictField) \
    X(Entities_IconPoolClass) \
    X(Entities_IconPoolObjectField) \
    X(Entities_FloatingTextServiceClass) \
    X(Entities_FloatingTextParentField) \
    X(Entities_AnimatorSkinsListField) \
    X(Entities_FactoryClass) \
    X(Entities_FactoryInitMethod) \
    X(Entities_SolversClass) \
    X(Entities_SolversInitMethod) \
    X(Entities_OptionsClass) \
    X(Entities_WsClass) \
    X(Entities_WsField) \
    X(Entities_YhClass) \
    X(Entities_TnClass) \
    X(Entities_LookServiceClass) \
    X(Entities_LookPlayerField) \
    X(Entities_LookStaticField) \
    X(Entities_LookCacheMethod) \
    X(Entities_LookResolveMethod) \
    X(Entities_LookCopyMethod) \
    X(Entities_ConverterDictClass) \
    X(Entities_ConverterDictField) \
    X(Entities_ConverterRegClass) \
    X(Entities_ConverterRegField) \
    X(Entities_RegistryEvsClass) \
    X(Entities_RegistryEvsField) \
    X(Entities_ManagerClass) \
    X(Entities_ManagerBusField) \
    X(Entities_PopulationClass) \
    X(Entities_PopulationServiceField) \
    X(Entities_PopulationContextField) \
    X(Entities_PopulationMethod) \
    X(Entities_RenderServiceClass) \
    X(Entities_RenderServiceBusField) \
    X(Entities_AnimatedObjectField) \
    X(Entities_PlayerClass) \
    X(Entities_PlayerIdMethod) \
    X(Entities_PlayerLookMethod) \
    X(Entities_InfoIdMethod) \
    X(Entities_PopulationContextClass) \
    X(Entities_PopulationInfosMethod) \
    X(Entities_PopulationActorsMethod) \
    X(Entities_PopulationInfosClass) \
    X(Entities_PopulationInfoByIdMethod) \
    X(Entities_PopulationActorsClass) \
    X(Entities_PopulationActorByIdMethod) \
    X(Entities_AggroServiceClass) \
    X(Entities_AggroCtsDictField) \
    X(Entities_AggroListField) \
    X(Entities_AggroSingleCtsField) \
    X(Input_ServiceClass) \
    X(Input_ServiceBusField) \
    X(Audio_ServiceClass) \
    X(Audio_ServiceBusField) \
    X(Audio_ServiceAmbianceField) \
    X(Audio_ServiceMusicField) \
    X(Audio_ServicePlaylistField) \
    X(Audio_ServiceInGameFlagField) \
    X(Audio_ServiceMusicGuidField) \
    X(Audio_ServiceAmbianceGuidField) \
    X(Audio_ApplyVolumesMethod) \
    X(Audio_ApplyPlaylistMethod) \
    X(Audio_MasterServiceClass) \
    X(Audio_MasterFlagBackingField)

#define SHARED_ENGINE_DECLARE_SYM(name) extern const char* name;
SHARED_ENGINE_STRING_SYMBOLS(SHARED_ENGINE_DECLARE_SYM)
#undef SHARED_ENGINE_DECLARE_SYM

extern std::uint32_t Entities_PopulationNoEntitySite;

extern std::array<const char*, 10> Ui_LayerStaticFields;
extern std::array<const char*, 4> World_MapDataTextureFields;
extern std::array<const char*, 4> World_FrustumShapeFields;
extern std::array<const char*, 7> Entities_FactoryRefFields;
extern std::array<const char*, 3> Entities_SolversRefFields;
extern std::array<const char*, 3> Entities_OptionsRefFields;
extern std::array<const char*, 2> Entities_YhRefFields;
extern std::array<const char*, 2> Entities_TnRefFields;
extern std::array<const char*, 2> Entities_FactoryBoundsFields;
extern std::array<const char*, 3> Entities_PopulationDepFields;

extern std::array<std::pair<const char*, const char*>, 6> World_ZoneRenderers;

enum class StaticIsolationMode : std::uint8_t {
    MutableOnly = 0,
    MutableAndReadonlyCollections = 1,
};

struct StaticIsolationEntry {
    const char* space;
    const char* name;
    StaticIsolationMode mode;
};

extern std::vector<StaticIsolationEntry> StaticIsolationClasses;

bool LoadRuntimeSymbols(std::string_view symbolsJsonText, std::uint32_t populationNoEntitySite, std::string& outError);
bool AreRuntimeSymbolsLoaded() noexcept;

} // namespace shared_engine::symbols
