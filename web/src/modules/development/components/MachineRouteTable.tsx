import { Fragment } from 'react';
import { Box, Link, Stack, Table, TableBody, TableCell, TableHead, TableRow, ToggleButton, ToggleButtonGroup, Typography } from '@mui/material';
import { operationTotals, setupSide, type MachineRoute, type MachineOperation } from '../machineRoutes';
type T = (key: string, vars?: Record<string,unknown>)=>string;
const number=(v?:number|null,digits=1)=>v==null || !Number.isFinite(v) ? '—' : Number(v.toFixed(digits)).toString();
const sticky=(index:number)=>index<2 ? {position:'sticky',left:index===0?0:44,zIndex:1,bgcolor:'background.paper',minWidth:index===0?44:180} as const : {};
export function MachineRouteSelector({routes,active,onChange,t}:{routes:MachineRoute[];active?:MachineRoute;onChange:(id:string)=>void;t:T}) {
  return <Stack sx={{my:1}} gap={1}>
    <ToggleButtonGroup exclusive value={active?.id??null} onChange={(_,value:string|null)=>{if(value)onChange(value);}} sx={{flexWrap:'wrap'}}>
      {routes.map(route=><ToggleButton key={route.id} value={route.id} disabled={!route.feasible}>
        {t(`machining.route_${route.id}`)} — {number(route.totals.total_min)} {t('machining.minuteUnit')} · {t('machining.routeTools',{count:route.unknown_tool_count?`${route.totals.tool_count}+?`:route.totals.tool_count})}{route.fastest?` · ${t('machining.routeFastest')}`:''}
      </ToggleButton>)}
    </ToggleButtonGroup>
    {routes.filter(r=>!r.feasible).map(r=><Typography key={r.id}>{t(`machining.route_${r.id}`)}: {t(`machining.routeReason_${r.reason_code}`,{count:r.reason_count??0})}</Typography>)}
  </Stack>;
}
const operationLabel=(op:MachineOperation,t:T)=>{
  const keys:Record<string,string>={engraving:'engraving',turning:'turning',turning_rough:'turning',turning_finish:'turning',roughing:'roughMilling',milling:'finishMilling',drilling:'drill',threading:'tap',countersink:'countersinkOperation',reaming:'routeReaming',boring:'routeBoring',od_grooving:'groovingOperation',id_grooving:'internalGroovingOperation',thread_turning:'threadProcessOperation'};
  const types=op.operations??[op.type];
  const label=types.map(k=>t(`machining.${keys[k]??'operation'}`)).join(' / ')+(op.thread?` ${op.thread}`:'')+(op.holes&&op.holes>1?` (${op.holes})`:'');
  const stage=t(`machining.${op.stage==='rough'||op.stage==='finish' ? op.stage : 'other'}`);
  const shared = op.small_shared_piece ? ` - ${t('machining.oneSmallCutterForBoth')}` : '';
  return (stage ? `${label} (${stage})` : label) + shared;
};
export default function MachineRouteTable({route,selected,onSelect,t}:{route:MachineRoute;selected:string|null;onSelect:(id:string)=>void;t:T}) {
  const headings=['routeNo','operation','routeMachine','routeSetupSide','routeTool','routeRpm','routeFeed','routeDepthStep','routeRemovedArea','routeStickout','routeCutting','routeTotal'];
  const total=operationTotals(route.operations);
  const sumRow=(key:string,label:string,value:ReturnType<typeof operationTotals>)=><TableRow key={key} sx={{bgcolor:'action.hover'}}>
    <TableCell colSpan={9} sx={{fontWeight:600}}>{label}</TableCell><TableCell>{t('machining.routeOther')}: {number(value.other_min)}</TableCell><TableCell>{number(value.cutting_min)}</TableCell><TableCell>{value.complete?number(value.total_min):'—'}</TableCell>
  </TableRow>;
  return <>
    <Box sx={{overflowX:'auto',maxWidth:'100%'}}><Table size="small" sx={{minWidth:1400}}>
      <TableHead><TableRow>{headings.map((k,i)=><TableCell key={k} sx={sticky(i)}>{t(`machining.${k}`)}</TableCell>)}</TableRow></TableHead>
      <TableBody>{route.totals.setups.map(setup=>{
        const rows=route.operations.filter(op=>op.setup===setup.setup);
        return <Fragment key={setup.setup}>{rows.map(op=><TableRow hover key={op.id} selected={selected===op.id} onClick={()=>onSelect(op.id)} sx={{cursor:'pointer'}}>
          <TableCell sx={sticky(0)}>{op.sequence}</TableCell><TableCell sx={sticky(1)}>{operationLabel(op,t)}</TableCell>
          <TableCell>{t(`machining.route_${op.machine}`)}</TableCell><TableCell>{op.setup}, {t(`machining.${setupSide(op.side_up)}`)}</TableCell>
          <TableCell>{op.required_tool?t('machining.toolRequired',{diameter:op.diameter_mm,reach:op.required_reach_mm}):op.type==='engraving'?t('machining.engravingTool'):op.tool??'—'}{op.article && op.source_url?.startsWith('https://') && <> <Link href={op.source_url} target="_blank" rel="noopener noreferrer" onClick={e=>e.stopPropagation()}>{op.article}</Link></>}</TableCell>
          <TableCell>{number(op.rpm,0)}{op.rpm!=null&&op.assumed?<Box component="sup" sx={{color:'text.secondary'}}>*</Box>:null}</TableCell>
          <TableCell>{number(op.feed_mm_min)}{op.feed_mm_min!=null&&op.assumed?<Box component="sup" sx={{color:'text.secondary'}}>*</Box>:null}</TableCell>
          <TableCell>{number(op.ap_mm)} / {number(op.ae_mm)}{op.ap_mm!=null&&<Box component="sup" sx={{color:'text.secondary'}}>*</Box>}</TableCell>
          <TableCell>{op.removed_mm3!=null?`${number(op.removed_mm3/1000)} cm³`:op.finished_area_mm2!=null?`${number(op.finished_area_mm2/100)} cm²`:'—'}</TableCell>
          <TableCell>{number(op.needed_stickout_mm)} {op.collet_size??''}{op.needs_slim_nut&&<Box>{t('machining.toolSlimNut')}</Box>}</TableCell>
          <TableCell>{number(op.cutting_min,2)}{op.cutting_min!=null&&<Box component="sup" sx={{color:'text.secondary'}}>*</Box>}</TableCell><TableCell>{number(op.total_min,2)}{op.total_min!=null?<Box component="sup" sx={{color:'text.secondary'}}>*</Box>:null}</TableCell>
        </TableRow>)}{sumRow(`${setup.setup}-sum`,t('machining.routeSubtotal',{setup:setup.setup}),operationTotals(rows))}</Fragment>;
      })}{sumRow('total',t('machining.routeTotals'),total)}</TableBody>
    </Table></Box>
    <Typography sx={{my:1}}>{t('machining.routeAssumedLegend',{minutes:route.tool_allowance_each_min??2})}</Typography>
  </>;
}
