(() => {
  const BGG_IMAGE_DOMAINS = [
    'geekdo-images.com',
    'boardgamegeek.com',
  ];

  const hasValue = (value) => value !== null && value !== undefined && String(value).trim() !== '';

  const isHttpsUrl = (value) => {
    try {
      return new URL(value).protocol === 'https:';
    } catch (error) {
      return false;
    }
  };

  const isBggImageUrl = (value) => {
    try {
      const url = new URL(value);
      if (url.protocol !== 'https:' || url.username || url.password) {
        return false;
      }
      return BGG_IMAGE_DOMAINS.some((domain) => (
        url.hostname === domain || url.hostname.endsWith(`.${domain}`)
      ));
    } catch (error) {
      return false;
    }
  };

  const formatWeight = (value) => {
    if (!hasValue(value)) return null;
    const weight = Number.parseFloat(value);
    return Number.isFinite(weight) ? weight.toFixed(2) : value;
  };

  const reservationThreshold = (bestPlayers, maxPlayers) => {
    const best = Number.parseInt(bestPlayers, 10);
    const max = Number.parseInt(maxPlayers, 10);
    return Number.isFinite(max) && max > 0 ? Math.min(best, max) : best;
  };

  const BggUtils = {
    hasValue,
    isHttpsUrl,
    isBggImageUrl,
    formatWeight,
    reservationThreshold,
  };

  if (typeof module !== 'undefined' && module.exports) {
    module.exports = BggUtils;
  }
  globalThis.BggUtils = BggUtils;
})();
