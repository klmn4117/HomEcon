import { useEffect, useRef, useState } from 'react';

export default function useCreateFormScroll() {
  const heading = useRef(null);
  const [request, setRequest] = useState(0);
  useEffect(() => {
    if (!request || !heading.current) return;
    // Move keyboard focus without opening the on-screen keyboard on mobile.
    heading.current.focus({ preventScroll: true });
    heading.current.scrollIntoView?.({
      block: 'start',
      behavior: window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
        ? 'instant'
        : 'smooth',
    });
  }, [request]);
  return [heading, () => setRequest((n) => n + 1)];
}
