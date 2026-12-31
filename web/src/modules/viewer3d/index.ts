export { default as UnifiedViewer } from './internal/UnifiedViewer';
export type { UnifiedViewerProps } from './internal/UnifiedViewer';
export type { ObjectSceneAdapter } from './internal/ModelCanvas';
export type { ViewerToolbarSpec } from './internal/toolbarSpec';
export { default as PartTree } from './internal/PartTree';
export type { PartTreeProps } from './internal/PartTree';
export type { PartGroup } from './internal/model3d';
export { viewerFrameSx, FRAME_HEIGHT_CSS, FRAME_MAX_WIDTH_CSS } from './frame';
export type { ActiveMeshPart } from './internal/activeScene';
export { jet, fieldRgb, fieldVertexColours, jet01, bandColor, N_BANDS, BAND_VERT, BAND_FRAG } from './internal/fieldColour';
export type { Rgb } from './internal/fieldColour';
// The 2-D field map viewer (stage 4) with its data contract, scales and colour helpers; the hosts' own import paths (common/fieldOutput, simulation/fieldView) re-export these.
export { default as FieldMapViewer } from './internal/FieldMapViewer';
export type { FieldMapViewerProps, MapView } from './internal/FieldMapViewer';
export * from './internal/fieldOutput';
export * from './internal/fieldScale';
export { guardCanvas } from './internal/webglGuard';
// Flow and heat (CFD): surfaces, stream lines and movable cuts of a flow result round the real motor.
export { default as FlowSceneViewer, FLOW_VIEW } from './internal/FlowSceneViewer';
export type { FlowSceneViewerProps, FlowLayer, FlowSection, FlowSolid, FlowProbe } from './internal/FlowSceneViewer';
export { calculatedRotor, rotorBodies } from './internal/flowRotor';
export { facing, isFlat, parseFlowGlb, planeOfPart, stackOf, normalOf, rangeMost, rangeOf } from './internal/flowCut';
export type { FlowPart, FlowRepeat, FlowStack } from './internal/flowCut';
// The 3-D field view: a solved volume with sections, arrows and field lines; the arithmetic runs in a background thread (fieldVolume.worker.ts).
export { default as FieldVolumeViewer } from './internal/FieldVolumeViewer';
export type { FieldVolumeViewerProps, FieldVolumeHandle } from './internal/FieldVolumeViewer';
export type { SectionDef, SectionKind } from './internal/fieldSections';
export { anglesOf, normalFrom, spanOf } from './internal/fieldSections';
export type { FlatMap } from './internal/fieldVolumeShapes';
export type { MeshInfo } from './internal/fieldVolumeJob';
export type { Quantity as VolumeQuantity, Range as VolumeRange } from './internal/fieldVolume';
export { packedArrays, sceneNameOf } from './internal/fieldVolumePack';
export { makeGltfLoader } from './internal/gltfLoader';
export { default as ModelCanvas } from './internal/ModelCanvas';
export type { ModelCanvasHandle } from './internal/ModelCanvas';
