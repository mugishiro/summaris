import { useEffect, useState } from 'react';
function localMidnight() {
  return new Date().setHours(0, 0, 0, 0);
}

export function useToday() {
  const [today, setToday] = useState(localMidnight);
  useEffect(() => {
    let timer: number;
    const sync = () => {
      window.clearTimeout(timer);
      if (document.hidden) return;
      setToday(localMidnight());
      const next = new Date().setHours(24, 0, 0, 0);
      timer = window.setTimeout(sync, next - Date.now());
    };
    sync();
    document.addEventListener('visibilitychange', sync);
    window.addEventListener('pageshow', sync);
    return () => {
      window.clearTimeout(timer);
      document.removeEventListener('visibilitychange', sync);
      window.removeEventListener('pageshow', sync);
    };
  }, []);
  return today;
}
