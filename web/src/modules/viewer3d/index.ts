export { default as UnifiedViewer } from './internal/UnifiedViewer';
export type { UnifiedViewerProps } from './internal/UnifiedViewer';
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
export type { FieldMapViewerProps } from './internal/FieldMapViewer';
export * from './internal/fieldOutput';
export * from './internal/fieldScale';
export { guardCanvas } from './internal/webglGuard';
// Flow and heat (CFD): surfaces, stream lines and movable cuts of a flow result round the real motor.
export { default as FlowSceneViewer } from './internal/FlowSceneViewer';
export type { FlowSceneViewerProps, FlowLayer, FlowSection, FlowProbe } from './internal/FlowSceneViewer';
export { parseFlowGlb, stackOf, normalOf, rangeMost, rangeOf } from './internal/flowCut';
export type { FlowPart, FlowRepeat, FlowStack } from './internal/flowCut';
