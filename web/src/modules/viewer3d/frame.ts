// The size of the window that shows a 3-D model (owner 2026-12-01: «сделай окно вывода 3D побольше по вертикали, а по горизонтали можно поменьше»).
// A motor seen from the side is taller than wide, so the frame is tall (about 78 % of the viewport height, never lower than 420 px) and only as wide as that
// height asks for (about square on a wide screen); on a narrow screen it is the full width.  ONE place: every page that frames a viewer imports this.
// Pure numbers + one style object: web/src/modules/viewer3d/tests/viewerFrame.test.mjs imports this file.

/** CSS: the same rule the numbers below follow. */
export const FRAME_HEIGHT_CSS = 'clamp(420px, 78vh, 1100px)';
export const FRAME_MAX_WIDTH_CSS = 'max(88vh, 640px)';

/** The frame's height in px for a viewport of `vh` px (the CSS above, for tests and for code that has to know). */
export const frameHeightPx = (vh: number): number => Math.min(1100, Math.max(420, 0.78 * vh));

/** The widest the frame gets on a wide screen: about square, never below 640 px. */
export const frameMaxWidthPx = (vh: number): number => Math.max(0.88 * vh, 640);

/** The frame's width in px in a column `colPx` wide (a narrow screen takes the whole column). */
export const frameWidthPx = (vh: number, colPx: number): number => Math.min(colPx, frameMaxWidthPx(vh));

/** MUI `sx` of the box around a UnifiedViewer. */
export const viewerFrameSx = {
  height: FRAME_HEIGHT_CSS, width: '100%', maxWidth: FRAME_MAX_WIDTH_CSS, mx: 'auto',
} as const;
