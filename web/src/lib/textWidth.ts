/** Width of a text in px, near enough for wrapping: a Chinese character is as wide as it is high. */
export function textWidth(s: string, size: number, bold = false): number {
  let w = 0;
  for (const c of s) w += c.codePointAt(0)! > 0x2e7f ? 1 : /[ilj.,:;'|!()[\]]/.test(c) ? 0.31 : /[A-ZMWm@%]/.test(c) ? 0.72 : 0.56;
  return w * size * (bold ? 1.06 : 1);
}
