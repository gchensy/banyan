/**
 * The backend's rules for new users (services/identity.py, schemas/identity.py), checked in the
 * forms only to say so before submitting; the server stays the judge.
 */
export const USERNAME = /^[a-z0-9][a-z0-9._-]{2,31}$/;
export const MIN_PASSWORD = 10;
export const MAX_PASSWORD = 128;
