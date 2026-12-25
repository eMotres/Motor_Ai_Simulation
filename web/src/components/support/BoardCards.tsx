/**
 * The assistant's cards about circuit boards (owner 2026-12-25): the file set of a revision as the server proposes it, and the recorded set with what looks wrong.
 * Loaded only when such a card arrives: the words and the file list are the ones of the board's own page.  Every button here only asks for another proposal;
 * the set is recorded by the press of the card (OperationCard), and the assembly variants are given on the page.
 */
import { useState, type ReactNode } from 'react';
import { Box, Button, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import type { Operation, OperationInput, TwoNames } from '../../lib/supportFlow';
import BoardOrderDialog from '../../modules/production/components/BoardOrderDialog';
import { BoardFiles, useParamsText, useWarningText } from '../../modules/production/components/BoardSet';
import type { BoardAnswer, BoardQuestion, BoardSet } from '../../modules/production/types';
import { button, soft, text, warn } from './cardStyles';

/** The marks of the file list, at the smallest size of this window. */
const marks = { '& .MuiChip-root': { fontSize: 12 } };

type Of<K> = Extract<Operation, { kind: K }>;
interface Shared { two: (n?: TwoNames) => string; busy: boolean; again: (input: OperationInput, name?: string) => void; /** the page of this board */ page: ReactNode }

/** What the set says about itself: how the board is made, and every warning once (with the variant it is about). */
function About({ set }: { set: BoardSet }) {
  const { t } = useTranslation('production');
  const say = useWarningText();
  const params = useParamsText()(set.params);
  return (
    <>
      <Typography sx={text}>{t(set.assembly ? 'boards.withAssembly' : 'boards.bare')}{params ? `, ${params}` : ''}</Typography>
      {set.variants.flatMap((v) => v.warnings.map((w) => (
        <Typography key={`${v.name}|${w.key}`} data-testid="operation-board-warning" sx={warn}>{v.name ? `${v.name}: ` : ''}{say(w)}</Typography>
      )))}
    </>
  );
}

export function BoardSetCard({ card, two, busy, again, page, press }: Shared & { card: Of<'board_set'>; press: ReactNode }) {
  const { t } = useTranslation('support');
  const { t: tp } = useTranslation('production');
  const role = (r?: string | null) => (r ? tp(`boards.role.${r}`) : '');
  const [failed, setFailed] = useState('');
  const step = (input: OperationInput | null | undefined, label: string, id: string) => (input
    ? <Button size="small" disabled={busy} data-testid={id} onClick={() => again(input)} sx={{ ...button, py: 0, minWidth: 0 }}>{label}</Button> : null);
  const revision = card.set?.revision || '?';
  return (
    <>
      <Typography sx={{ ...text, fontWeight: 700 }}>{t('operation.board.title')}: {two(card.part.name)}</Typography>
      <Typography sx={text}>{t('operation.board.revision')}: <b>{card.revision_was && card.revision_was !== revision ? `${card.revision_was} → ${revision}` : revision}</b></Typography>
      {card.set && <About set={card.set} />}
      {card.set && step(card.assembly, t(card.set.assembly ? 'operation.board.makeBare' : 'operation.board.makeAssembled'), 'operation-board-assembly')}
      {card.set?.files.map((f) => (
        <Box key={f.file_id} data-testid="operation-board-file" sx={{ borderTop: '1px solid var(--line-soft)', py: 0.4, ...marks }}>
          <BoardFiles ctx={card} set={{ ...card.set!, files: [f] }} onError={setFailed} />
          <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 0.5 }}>
            {step(card.unchanged[f.file_id], t('operation.board.unchanged'), 'operation-board-unchanged')}
            {step(card.leave[f.file_id], t('operation.board.leaveOut'), 'operation-board-leave')}
          </Box>
        </Box>
      ))}
      {card.files_out.length > 0 && <Typography sx={{ ...text, fontWeight: 600, mt: 0.5 }}>{t('operation.board.notInSet')}</Typography>}
      {card.files_out.map((f, i) => (
        <Box key={f.file_id ?? `${f.name}${i}`} data-testid="operation-board-out">
          <Typography component="span" sx={{ ...soft, overflowWrap: 'anywhere' }}>{f.name}{role(f.role) ? ` (${role(f.role)})` : ''}: {t(`operation.board.out.${f.reason}`, { defaultValue: f.reason })}</Typography>
          {' '}{step(f.add, t('operation.board.takeIn'), 'operation-board-add')}
        </Box>
      ))}
      {failed && <Typography role="alert" sx={{ fontSize: 12, color: 'error.main' }}>{failed}</Typography>}
      {card.blocked ? (
        <Box sx={{ mt: 0.75, display: 'flex', flexDirection: 'column', gap: 0.5 }}>
          <Typography data-testid="operation-board-blocked" sx={{ ...text, fontWeight: 600 }}>{t(`operation.board.blocked.${card.blocked}`, { defaultValue: card.blocked, revision })}</Typography>
          {page}
        </Box>
      ) : press}
    </>
  );
}

export function BoardCheckCard({ card, two, busy, again, page }: Shared & { card: Of<'board_check'> }) {
  const { t } = useTranslation('support');
  const { t: tp } = useTranslation('production');
  const [failed, setFailed] = useState('');
  const { set, offer } = card;
  const clean = set && !card.newer.length && set.variants.every((v) => v.gerber && !v.warnings.length);
  return (
    <>
      <Typography sx={{ ...text, fontWeight: 700 }}>{t('operation.board.title')}: {two(card.part.name)}</Typography>
      {set ? (
        <>
          <Typography sx={text}>{t('operation.board.revision')}: <b>{set.revision}</b></Typography>
          <About set={set} />
          {set.variants.some((v) => !v.gerber) && <Typography sx={warn}>{tp('boards.noGerber')}</Typography>}
          <Box sx={marks}><BoardFiles ctx={card} set={set} onError={setFailed} /></Box>
        </>
      ) : <Typography sx={text}>{t('operation.board.noSet')}</Typography>}
      {clean && <Typography data-testid="operation-board-clean" sx={{ ...text, fontWeight: 600, mt: 0.5 }}>{t('operation.board.clean')}</Typography>}
      {card.newer.length > 0 && <Typography sx={{ ...text, fontWeight: 600, mt: 0.5 }}>{t(set ? 'operation.board.newer' : 'operation.board.found')}</Typography>}
      {card.newer.map((f, i) => (
        <Typography key={i} data-testid="operation-board-newer" sx={soft}>{f.name}{f.role ? ` (${tp(`boards.role.${f.role}`)})` : ''}</Typography>
      ))}
      {failed && <Typography role="alert" sx={{ fontSize: 12, color: 'error.main' }}>{failed}</Typography>}
      <Box sx={{ mt: 0.75, display: 'flex', flexWrap: 'wrap', gap: 1 }}>
        {offer && <Button size="small" variant="contained" data-testid="operation-offer" disabled={busy} onClick={() => again(offer.input, offer.name)} sx={button}>{t('operation.board.propose')}</Button>}
        {page}
      </Box>
    </>
  );
}

/** What a person answers for the boards of a draft before it is made. */
export function BoardAnswers({ place, ...rest }: { place: { die: string; config: string }; questions: BoardQuestion[]; lang: 'en' | 'zh'; busy: boolean; onClose: () => void; onAnswer: (boards: Record<string, BoardAnswer>) => void }) {
  return <BoardOrderDialog ctx={place} {...rest} />;
}
