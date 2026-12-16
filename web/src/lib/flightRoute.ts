/** Canonical URL handling for the Flight tab (direct link /flight or ?tab=flight).  No router needed; pure for node --test. */
export function isFlightRoute(input: string): boolean {
  const url = new URL(input, 'https://flight.invalid');
  return /^\/flight\/?$/i.test(url.pathname) || url.searchParams.get('tab')?.toLowerCase() === 'flight';
}
