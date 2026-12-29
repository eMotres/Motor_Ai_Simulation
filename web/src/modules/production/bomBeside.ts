/** Where the opened part of the parts list stands (owner 2026-12-29: to the right of the list, not below it).
 *  From BESIDE_FROM on it stands beside the list; the list then shows only its main columns, with the prices from MONEY_FROM on. */
export const BESIDE_FROM = 1100;
export const MONEY_FROM = 1600;

/** The table's columns, counted from 1: # · name · kind · per motor · order · status · ordered · due · received · [price · total · currency · note] · material · coating */
const ALWAYS_HIDDEN = [3, 7, 8, 9];

export interface BomBeside { beside: boolean; money: boolean; listWidth: number; hidden: (hasCost: boolean) => number[] }

export function bomBeside(width: number, table: boolean): BomBeside {
  const beside = table && width >= BESIDE_FROM;
  const money = width >= MONEY_FROM;
  return {
    beside,
    money,
    listWidth: money ? 720 : 470,
    hidden: (hasCost) => (hasCost ? [...ALWAYS_HIDDEN, ...(money ? [] : [10, 11]), 12, 13, 14, 15] : [...ALWAYS_HIDDEN, 10, 11]),
  };
}
