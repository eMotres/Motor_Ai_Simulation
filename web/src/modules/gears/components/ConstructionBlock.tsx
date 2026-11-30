// The "Construction" block of a planetary stage in the editor (owner 2026-11-30): the pin, the carrier, the ring fixation, the shafts and the torque joints (a key, a spline,
// or "integral": one part, no joint).  Plain number fields in the server's own names, the same 422 path mapping as the gears; a part that is absent is DERIVED by the server
// from the gear sizes and drawn with a "derived" mark - nothing is invented here.
import { Box, Button, MenuItem, TextField, Tooltip, Typography } from '@mui/material';
import { useTranslation } from 'react-i18next';
import { JOINT_FIELDS, PART_FIELDS, defaultPart, getPart, jointChoice, setField, setJoint, setPart, type FieldDef, type JointChoice, type JointSide, type PartKey } from '../constructionEdit';
import type { PlainStage } from '../types';
import { NumField } from './parts';

interface Props { stage: PlainStage; index: number; onChange: (next: PlainStage) => void; errors: Record<string, string> }

export default function ConstructionBlock({ stage, index, onChange, errors }: Props) {
  const { t } = useTranslation('gears');
  const err = (part: string, key: string) => errors[`/stages/${index}/${part}/${key}`];
  const label = (key: string) => t(`construction.edit.f.${key}`, { defaultValue: key });

  const fields = (part: string, defs: FieldDef[]) => {
    const cur = getPart(stage, part);
    if (!cur) return null;
    return defs.map((d) => d.kind === 'select' ? (
      <TextField key={d.key} select size="small" label={label(d.key)} value={String(cur[d.key] ?? d.options![0])} sx={{ width: 120 }} slotProps={{ inputLabel: { shrink: true } }}
        error={!!err(part, d.key)} onChange={(e) => onChange(setField(stage, part, d.key, d.key === 'n_plates' ? Number(e.target.value) : e.target.value))}>
        {d.options!.map((o) => <MenuItem key={o} value={o}>{o}</MenuItem>)}
      </TextField>
    ) : (
      <NumField key={d.key} label={label(d.key)} tip={t(`construction.edit.tip.${d.key}`, { defaultValue: '' })} value={typeof cur[d.key] === 'number' ? (cur[d.key] as number) : undefined} width={96}
        step={d.step} error={err(part, d.key)} onChange={(v) => onChange(setField(stage, part, d.key, d.step === 1 ? Math.round(v) : v))} />
    ));
  };

  const group = (key: PartKey) => {
    const on = !!getPart(stage, key);
    return (
      <Box key={key} data-testid={`gears-part-${key}-${index}`} sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
        <Tooltip title={on ? t('construction.edit.removeTip') : t('construction.edit.derivedTip')}>
          <Button size="small" variant={on ? 'contained' : 'outlined'} sx={{ textTransform: 'none', minWidth: 150 }} data-testid={`gears-part-toggle-${key}-${index}`}
            onClick={() => onChange(setPart(stage, key, on ? null : defaultPart(key, stage)))}>{on ? '- ' : '+ '}{t(`construction.edit.part.${key}`)}</Button>
        </Tooltip>
        {on ? fields(key, PART_FIELDS[key]) : <Typography sx={{ fontSize: 12, color: 'var(--text-3)' }}>{t('construction.edit.derivedNote')}</Typography>}
      </Box>
    );
  };

  const joint = (side: JointSide) => {
    const choice = jointChoice(stage, side);
    const specKey = side === 'in' ? 'key_or_spline_in' : 'key_or_spline_out';
    return (
      <Box key={side} data-testid={`gears-joint-${side}-${index}`} sx={{ display: 'flex', gap: 1, alignItems: 'center', flexWrap: 'wrap' }}>
        <TextField select size="small" label={t(`construction.edit.joint.${side}`)} value={choice} sx={{ minWidth: 200 }} slotProps={{ inputLabel: { shrink: true } }}
          onChange={(e) => onChange(setJoint(stage, side, e.target.value as JointChoice, Number(getPart(stage, side === 'in' ? 'input_shaft_section' : 'output_shaft_section')?.diameter_mm ?? 6)))}>
          <MenuItem value="">{t('construction.edit.joint.none')}</MenuItem>
          <MenuItem value="integral">{t('construction.edit.joint.integral')}</MenuItem>
          <MenuItem value="key">{t('construction.edit.joint.key')}</MenuItem>
          <MenuItem value="spline">{t('construction.edit.joint.spline')}</MenuItem>
        </TextField>
        {(choice === 'key' || choice === 'spline') && fields(specKey, JOINT_FIELDS[choice])}
      </Box>
    );
  };

  return (
    <Box data-testid={`gears-construction-block-${index}`} sx={{ display: 'flex', flexDirection: 'column', gap: 0.75, mt: 1, pt: 1, borderTop: '1px dashed var(--line)' }}>
      <Typography sx={{ fontSize: 12.5, fontWeight: 600 }}>{t('construction.edit.title')}</Typography>
      {(['planet_pin', 'carrier', 'ring_rim_fixation', 'input_shaft_section', 'output_shaft_section'] as PartKey[]).map(group)}
      {joint('in')}
      {joint('out')}
    </Box>
  );
}
