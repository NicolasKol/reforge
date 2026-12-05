import react from '@vitejs/plugin-react';
import { defineConfig } from 'vitest/config';

// Local only: the dev server binds to loopback, and the app loads nothing
// from outside its own origin (fonts come from node_modules, data from
// public/data).
export default defineConfig({
  plugins: [react()],
  server: { host: '127.0.0.1', port: 5173, strictPort: true },
  preview: { host: '127.0.0.1', port: 4173, strictPort: true },
  build: { chunkSizeWarningLimit: 900 },
  test: {
    environment: 'node',
    include: ['tests/**/*.test.ts'],
    testTimeout: 30000,
  },
});
