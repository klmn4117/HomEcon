import { useEffect, useRef, useState } from 'react';

export default function useFormScroll() {
  const target = useRef(null);
  const [request, setRequest] = useState(0);
  useEffect(() => {
    if (!request || !target.current) return;
    // Move keyboard focus without opening the on-screen keyboard on mobile.
    target.current.focus({ preventScroll: true });
    target.current.scrollIntoView?.({
      block: 'start',
      behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
        ? 'instant'
        : 'smooth',
    });
  }, [request]);
  return [target, () => setRequest((n) => n + 1)];
}
