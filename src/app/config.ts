/**
 * Where the API lives. Empty hides uploads and accounts and only shows the sample gallery,
 * which is what the GitHub Pages demo does. The real site serves the API at its own address.
 */
export const API_URL =
  location.port === '4200'
    ? 'http://localhost:8000'
    : location.hostname.endsWith('github.io')
      ? ''
      : location.origin;
