/** Set this to the hosted API's address to switch on uploads for the public site. */
const PRODUCTION_API_URL = '';

const isLocal = ['localhost', '127.0.0.1'].includes(location.hostname);

/** Empty means uploads and sharing are hidden and only the sample gallery is shown. */
export const API_URL = isLocal ? 'http://localhost:8000' : PRODUCTION_API_URL;
