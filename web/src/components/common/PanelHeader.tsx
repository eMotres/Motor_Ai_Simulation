/**
 * PanelHeader - the ONE header row of every top tab (owner 2026-10-30): main menu, then the context strip, then this
 * row: the panel's label, its sub-tabs (when the panel has sections) and its actions.  App draws the row for every
 * tab; a panel that has sections or actions hands them to it with <HeaderTabs> / <HeaderRight> (a portal into the
 * row), so the state stays in the panel and the row looks the same everywhere.
 *
 * Both portals render only while their panel's tab is the open one: a keep-mounted panel that is hidden must not
 * draw its tabs into another tab's header.
 */
import React, { createContext, useContext, useMemo, useState } from 'react';
import { createPortal } from 'react-dom';
import { Box, Typography } from '@mui/material';
import { useUIStore } from '../../stores/uiStore';
import { SUB_TAB_HEIGHT } from './SubTabs';

interface Slots {
  tabs: HTMLElement | null;
  right: HTMLElement | null;
  setTabs: (el: HTMLElement | null) => void;
  setRight: (el: HTMLElement | null) => void;
}

const noop = () => undefined;
const SlotsCtx = createContext<Slots>({ tabs: null, right: null, setTabs: noop, setRight: noop });

export const PanelHeaderProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [tabs, setTabs] = useState<HTMLElement | null>(null);
  const [right, setRight] = useState<HTMLElement | null>(null);
  const value = useMemo(() => ({ tabs, right, setTabs, setRight }), [tabs, right]);
  return <SlotsCtx.Provider value={value}>{children}</SlotsCtx.Provider>;
};

interface HeaderProps {
  label: React.ReactNode;
  /** Sub-tabs the shell itself owns (the Simulations members); a panel's own tabs come in through <HeaderTabs>. */
  tabs?: React.ReactNode;
  testId?: string;
  framed?: boolean;
  controlsWidth?: number;
  ready?: boolean;
  unavailable?: boolean;
  framedOwnTab?: React.ReactNode;
  framedBack?: React.ReactNode;
}

export const PanelHeader: React.FC<HeaderProps> = ({ label, tabs, testId, framed = false, controlsWidth = 44, ready = false, unavailable = false, framedOwnTab, framedBack }) => {
  const { setTabs, setRight } = useContext(SlotsCtx);
  return (
    <Box data-testid={testId ?? 'panel-header'} sx={{
      display: 'flex', alignItems: 'center', gap: 1, flexWrap: 'wrap', px: 3, py: 0.25, minHeight: SUB_TAB_HEIGHT + 2,
      bgcolor: 'background.paper', borderBottom: '1px solid', borderColor: 'divider', flexShrink: 0,
      // an open project shows its own name here: the name of the top tab beside it says nothing (owner 2026-12-28)
      '&:has([data-header-title]) > [data-header-label]': { display: 'none' },
      // no label (the chat's frame): nothing may stand on a line of its own beside wide tabs
      ...(label ? {} : { '&:has([data-header-right]:empty) > [data-header-spacer]': { display: 'none' } }),
      // phone width, a panel with sub-tabs and no actions (a project, a production): the label row held only the name of the top tab
      // that is already underlined above it, 40 px of a 780 px screen - the sub-tabs row is the header there (mobile audit 2026-11)
      '@media (max-width:599.95px)': {
        '&:has([data-header-tabs]:not(:empty)):has([data-header-right]:empty) > [data-header-label], &:has([data-header-tabs]:not(:empty)):has([data-header-right]:empty) > [data-header-spacer]': { display: 'none' },
        '&:has([data-header-tabs]:not(:empty))': { px: 1 },
        // the motor list: its controls fill several lines, they begin at the left edge and use the whole width (owner 2026-12-24)
        '&:has([data-testid="motors-controls"])': { px: 1, py: 0.5 },
        '&:has([data-testid="motors-controls"]) > [data-header-label], &:has([data-testid="motors-controls"]) > [data-header-spacer]': { display: 'none' },
        '&:has([data-testid="motors-controls"]) > [data-header-right]': { flex: '1 1 100%', justifyContent: 'flex-start' },
      },
      ...(framed && ready ? { height: 40, minHeight: 40, px: 1, py: 0, flexWrap: 'nowrap', overflow: 'hidden',
        // The host's own controls occupy this corner; none of the menu can pass beneath them.
        pr: `${controlsWidth + 8}px`,
        '& [data-header-tabs] [data-framed-open]': { display: 'none' },
        '&:has([data-header-title]) > [data-header-label]': { display: 'flex' },
        '@media (max-width:599.95px)': { px: 1, pr: `${controlsWidth + 8}px`, gap: 0.5,
          // a phone has the place in the tree in the chat's own title right above: the menu gets the room
          '& > [data-header-label], &:has([data-header-title]) > [data-header-label]': { display: 'none' },
          '& [data-header-tabs] .MuiTabs-scrollButtons': { display: 'none' } },
      } : framed ? { '& [data-header-label]': { display: 'none' } } : {}),
      ...(framed && unavailable ? { display: 'none' } : {}),
    }}>
      {framed && framedBack}
      {label && (framed ? <Box data-header-label sx={{ flex: '0 1 auto', minWidth: 40, maxWidth: '40%', overflow: 'hidden' }}>{label}</Box>
        : <Typography data-header-label variant="subtitle2" sx={{ whiteSpace: 'nowrap' }}>{label}</Typography>)}
      {/* phone width: the tabs take their own full-width line under label + actions */}
      <Box ref={setTabs} data-header-tabs sx={framed && ready ? { flex: 1, minWidth: 0, overflow: 'hidden', '&:empty': { display: 'none' }, '& .MuiTabs-root': { maxWidth: '100%' } }
        : { order: { xs: 3, sm: 0 }, flex: { xs: '1 1 100%', sm: '0 1 auto' }, minWidth: 0, '&:empty': { display: 'none' } }}>
        {tabs}
      </Box>
      <Box data-header-spacer sx={{ flex: framed && ready ? '0 0 0' : 1, order: { xs: 1, sm: 0 } }} />
      <Box ref={setRight} data-header-right sx={{ display: 'flex', alignItems: 'center', gap: 1, order: { xs: 2, sm: 0 }, ...(framed && ready ? { maxWidth: '30%', overflowX: 'auto', flexWrap: 'nowrap', flexShrink: 1 } : {}), '&:empty': { display: 'none' },
        // phone width: actions that do not fit beside each other go to the next line instead of over the edge of the screen
        '@media (max-width:599.95px)': framed && ready ? { minWidth: 0, maxWidth: '20%', overflowX: 'auto', flexWrap: 'nowrap' } : { flexWrap: 'wrap', justifyContent: 'flex-end', minWidth: 0, maxWidth: '100%', '& .MuiButton-root': { whiteSpace: 'nowrap' } } }} />
      {framed && framedOwnTab}
    </Box>
  );
};

function useOpen(tab: string | readonly string[]): boolean {
  const active = useUIStore((s) => s.activeTab) as string;
  return typeof tab === 'string' ? active === tab : tab.includes(active);
}

/** The panel's sub-tabs (a <SubTabs>), drawn in the header row while `tab` is open. */
export const HeaderTabs: React.FC<{ tab: string | readonly string[]; children: React.ReactNode }> = ({ tab, children }) => {
  const { tabs } = useContext(SlotsCtx);
  const open = useOpen(tab);
  return tabs && open ? createPortal(children, tabs) : null;
};

/** The panel's header actions / info, drawn at the right end of the header row while `tab` is open. */
export const HeaderRight: React.FC<{ tab: string | readonly string[]; children: React.ReactNode }> = ({ tab, children }) => {
  const { right } = useContext(SlotsCtx);
  const open = useOpen(tab);
  return right && open ? createPortal(children, right) : null;
};
