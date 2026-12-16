import '@testing-library/jest-dom/vitest';
import { afterEach, vi } from 'vitest';
import { cleanup } from '@testing-library/react';

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.restoreAllMocks();
});
URL.createObjectURL = vi.fn(() => 'blob:test-receipt');
URL.revokeObjectURL = vi.fn();
