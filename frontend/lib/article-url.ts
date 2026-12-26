export function ensureStraitsTimesLink(url?: string | null): string | undefined {
  if (!url) {
    return undefined;
  }
  try {
    const parsed = new URL(url);
    if (!parsed.hostname.toLowerCase().endsWith('straitstimes.com')) {
      return url;
    }
    let updated = false;
    if (!parsed.searchParams.has('utm_source')) {
      parsed.searchParams.set('utm_source', 'rss');
      updated = true;
    }
    if (!parsed.searchParams.has('utm_medium')) {
      parsed.searchParams.set('utm_medium', 'referral');
      updated = true;
    }
    return updated ? parsed.toString() : url;
  } catch {
    return url;
  }
}
