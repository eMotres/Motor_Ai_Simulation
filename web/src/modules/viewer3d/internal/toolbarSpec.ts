/** `plane`: a flat 2-D scene (a mesh, a field map): the same row without the controls that need a third dimension (section, exploded view, measure). */
export type ViewerToolbarSpec = 'full' | 'simplified' | 'plane';
export type ViewerControl = 'navigation' | 'cube' | 'fit' | 'home' | 'projection' | 'tree' | 'section' | 'explode' | 'measure' | 'edges';
export function controlsFor(spec: ViewerToolbarSpec): ViewerControl[] {
  const basic: ViewerControl[] = ['navigation','cube','fit','home','projection','edges'];
  return spec === 'full' ? [...basic,'tree','section','explode','measure'] : spec === 'plane' ? [...basic,'tree'] : basic;
}
export const treeStartsCollapsed = (width: number): boolean => width < 900;
