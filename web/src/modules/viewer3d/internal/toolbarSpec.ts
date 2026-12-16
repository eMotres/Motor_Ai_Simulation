/** `field`: a scene that is a mesh or a solved field, not a CAD assembly (a flat mesh, a static 3-D field): the same row without section, exploded view and measure. */
export type ViewerToolbarSpec = 'full' | 'simplified' | 'field';
export type ViewerControl = 'navigation' | 'cube' | 'fit' | 'home' | 'projection' | 'tree' | 'section' | 'explode' | 'measure' | 'edges';
export function controlsFor(spec: ViewerToolbarSpec): ViewerControl[] {
  const basic: ViewerControl[] = ['navigation','cube','fit','home','projection','edges'];
  return spec === 'full' ? [...basic,'tree','section','explode','measure'] : spec === 'field' ? [...basic,'tree'] : basic;
}
export const treeStartsCollapsed = (width: number): boolean => width < 900;
