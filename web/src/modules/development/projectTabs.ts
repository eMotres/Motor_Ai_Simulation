// Which tabs a project has depends on what the project is (owner 2026-12-24: the menu must differ between projects; the ground drone is
// no motor and has no "Motors & results").
import type { ProjectType } from './projectType';

/** "Motors & results": always in a motor project and (as "Controller sim") in a controller project; in a propeller or other project
 *  only while a motor is linked to it. */
export function hasMotorsTab(type: ProjectType, linkedMotors: number): boolean {
  return type === 'motor' || type === 'controller' || linkedMotors > 0;
}
