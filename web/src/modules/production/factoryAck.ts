/** The revision banner of the FACTORY (owner 2026-12-08: «плашку только фабрике и на китайском»).
 *
 *  Only the OEM (factory) role sees "N published revisions not acknowledged by you": the owner, the engineers and the admins publish the
 *  revisions themselves.  The text is Chinese whatever the UI language, with the English line under it.  Pure (no React): `node --test`
 *  imports it.  The stored acknowledgements and the reminder e-mails are not touched by any of this. */
import type { CallerRole } from './types';

/** Who gets the banner, and the "Changes (N)" counter on the tab. */
export const factoryAckRole = (role: CallerRole | null | undefined): boolean => role === 'oem';

export const factoryAckLines = (count: number): { zh: string; en: string } => ({
  zh: `有 ${count} 个已发布的修订版您尚未确认：请先阅读变更内容并确认，然后再生产。`,
  en: `${count} published ${count === 1 ? 'revision is' : 'revisions are'} not acknowledged by you: read what changed and acknowledge it before you build.`,
});

/** The banner is one line: which versions wait, and what the newest of them says.  All of them are named, because one press confirms all. */
export function factoryAckLine(pending: ReadonlyArray<{ number: string; summary?: { en?: string; zh?: string } | null }>): { zh: string; en: string; what: { zh: string; en: string } } {
  const numbers = pending.map((r) => r.number);
  const newest = pending.length ? factoryRevisionLine(pending[pending.length - 1]) : { zh: '', en: '' };
  return { zh: `版本 ${numbers.join('、')} 待确认`, en: `Version ${numbers.join(', ')} to confirm`, what: { zh: newest.zh, en: newest.en } };
}

export const FACTORY_ACK_LABELS = {
  acknowledge: { zh: '已阅读并确认', en: 'Read and acknowledge' },
  confirm: { zh: '确认', en: 'Confirm' },
  seeChanges: { zh: '查看变更', en: 'See changes' },
} as const;

/** One line per revision the factory is about to confirm: the number and the one-line summary in Chinese (English when there is no Chinese). */
export function factoryRevisionLine(rev: { number: string; summary?: { en?: string; zh?: string } | null }): { number: string; zh: string; en: string } {
  const en = (rev.summary?.en ?? '').trim();
  const zh = (rev.summary?.zh ?? '').trim() || en;
  return { number: rev.number, zh, en };
}
