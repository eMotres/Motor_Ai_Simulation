import * as React from 'react';
import { Box, LinearProgress, Typography } from '@mui/material';

/** Stands in the editor's place while a model is fetched and opened: the editor itself is hidden until the model is ready, so its own
 *  progress line cannot be seen.  Mount it with a key per model, the seconds start with it. */
export default function EditorLoadingNote({ text }: { text: (seconds: number) => string }) {
  const [seconds, setSeconds] = React.useState(0);
  React.useEffect(() => {
    const started = Date.now();
    const timer = window.setInterval(() => setSeconds(Math.floor((Date.now() - started) / 1000)), 500);
    return () => window.clearInterval(timer);
  }, []);
  return <Box role="status" data-testid="cad-loading" sx={{ position: 'absolute', inset: 0, display: 'flex', alignItems: 'center', justifyContent: 'center', p: 2 }}>
    <Box sx={{ width: 260, maxWidth: '100%' }}>
      <Typography sx={{ fontSize: 14, mb: 1, textAlign: 'center' }}>{text(seconds)}</Typography>
      <LinearProgress />
    </Box>
  </Box>;
}
