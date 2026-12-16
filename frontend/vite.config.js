import { fileURLToPath } from 'node:url';
import { defineConfig, loadEnv } from 'vite';
import react from '@vitejs/plugin-react';

const repository = fileURLToPath(new URL('..', import.meta.url));

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, repository, 'HOMECON_');
  const target = env.HOMECON_DEV_API_URL || `http://127.0.0.1:${env.HOMECON_PORT || '8000'}`;
  return {
    plugins: [react()],
    base: '/ui/',
    server: {
      proxy: Object.fromEntries(
        [
          '/auth',
          '/categories',
          '/receipts',
          '/reports',
          '/users',
          '/settings',
          '/settlements',
          '/settlement-transfers',
        ].map((path) => [path, target]),
      ),
    },
    test: { environment: 'jsdom', setupFiles: ['./src/test-setup.js'], globals: true },
  };
});
