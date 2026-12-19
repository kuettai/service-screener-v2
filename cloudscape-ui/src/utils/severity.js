// One severity map for every service page, so a severity reads the same word
// and colour on the Dashboard, a service page and Findings by Check.
//
//   label      the word shown next to every finding
//   badge      Cloudscape Badge colour token
//   status     Cloudscape StatusIndicator type
//   text       Cloudscape Box colour token for a count
//   chart      chart series colour
//   rank       higher is worse; sorts High first
//
// shortcut: `chart` is a hex value until the hard-coded colours move to
// Cloudscape design tokens (PR-C, P11).

export const SEVERITY = {
  H: { code: 'H', label: 'High', badge: 'severity-high', status: 'error', text: 'text-status-error', chart: '#d13212', rank: 4 },
  M: { code: 'M', label: 'Medium', badge: 'severity-medium', status: 'warning', text: 'text-status-warning', chart: '#ff9900', rank: 3 },
  L: { code: 'L', label: 'Low', badge: 'severity-low', status: 'info', text: 'text-status-info', chart: '#0073bb', rank: 2 },
  I: { code: 'I', label: 'Informational', badge: 'severity-neutral', status: 'pending', text: 'text-status-inactive', chart: '#545b64', rank: 1 }
};

// High first.
export const SEVERITY_CODES = ['H', 'M', 'L', 'I'];

const UNKNOWN = { code: '', label: 'Unknown', badge: 'grey', status: 'stopped', text: 'text-status-inactive', chart: '#879596', rank: 0 };

const BY_WORD = {
  high: 'H',
  medium: 'M',
  low: 'L',
  info: 'I',
  informational: 'I'
};

/**
 * Look up a severity by code ('H') or word ('High', 'informational').
 * @param {string} value - Severity code or word
 * @returns {Object} Entry of SEVERITY, or an "Unknown" entry
 */
export const getSeverity = (value) => {
  if (!value) return UNKNOWN;
  const key = String(value).trim();
  const code = SEVERITY[key.toUpperCase()] && key.length === 1
    ? key.toUpperCase()
    : BY_WORD[key.toLowerCase()];
  return SEVERITY[code] || UNKNOWN;
};

/**
 * Compare two severities, worst first.
 */
export const compareSeverity = (a, b) => getSeverity(b).rank - getSeverity(a).rank;
