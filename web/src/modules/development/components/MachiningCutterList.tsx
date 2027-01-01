import { Box, Table, TableBody, TableCell, TableHead, TableRow, Typography } from '@mui/material';
import { sortedCutters } from '../machiningCutters';

export interface CommonCutter { id?: string; tool: string; kind?: string; pieces?: number; stages?: string[]; parts?: string[] }
type T=(key:string,vars?:Record<string,unknown>)=>string;

/** All tools needed for every part of the model: mills first, then drills, taps and the rest. */
export default function MachiningCutterList({cutters,parts,t}:{cutters:CommonCutter[];parts:Array<{id?:string;name?:string}>;t:T}) {
  const stages=(cutter:CommonCutter)=>{const own=(cutter.stages??[]).filter(stage=>stage==='rough'||stage==='finish');return own.length?own.map(stage=>t(`machining.${stage}`)).join(' + '):'—';};
  return <Box component="section" sx={{mt:3}}>
    <Typography sx={{fontWeight:700}}>{t('machining.commonCutters')}: {cutters.reduce((sum,cutter)=>sum+(cutter.pieces??1),0)}</Typography>
    <Box sx={{overflowX:'auto',maxWidth:'100%'}}><Table size="small" sx={{minWidth:720}}>
      <TableHead><TableRow>{['toolKind','routeTool','pieces','operation','parts'].map(key=><TableCell key={key}>{t(`machining.${key}`)}</TableCell>)}</TableRow></TableHead>
      <TableBody>{sortedCutters(cutters).map((cutter,index)=><TableRow key={cutter.id??`${cutter.tool}:${index}`}>
        <TableCell>{cutter.kind?t(`machining.toolKind_${cutter.kind}`):'—'}</TableCell>
        <TableCell>{cutter.tool}</TableCell>
        <TableCell>{cutter.pieces??1}</TableCell>
        <TableCell>{stages(cutter)}</TableCell>
        <TableCell>{(cutter.parts??[]).map(id=>parts.find(part=>part.id===id)?.name??id).join(', ')}</TableCell>
      </TableRow>)}</TableBody>
    </Table></Box>
  </Box>;
}
