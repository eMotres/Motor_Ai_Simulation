type Translator = (key:string)=>string;
// Display ordinals follow first use; geometry IDs remain stable.
export const setupOrder = <T extends string|number>(ids:T[]):T[]=>[...new Set(ids)];
export function cutterLabel(kind:string,names:Array<string|null|undefined>,t:Translator):string {
  const name=names.find(value=>value?.trim()&&!['-','\u2014'].includes(value.trim()));
  return name??(kind.startsWith('turning')?t('machining.latheTool'):'\u2014');
}
