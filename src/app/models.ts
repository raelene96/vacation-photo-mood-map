export type Mood = 'calm' | 'awe' | 'playful' | 'reflective' | 'textured' | 'surreal';
export type PhotoType = 'nature' | 'art' | 'architecture' | 'detail' | 'people';
export type PrivacyReason = 'face' | 'person' | 'place' | 'text';

export interface PhotoItem {
  id: number | string;
  title: string;
  src: string;
  location: string;
  date: string;
  type: PhotoType;
  moods: Mood[];
  colors: string[];
  aiCaption: string;
  /** Only set on uploaded photos. Empty means the photo can be shared. */
  reasons?: PrivacyReason[];
  /** Public places that may be in an uploaded photo. */
  places?: PlaceMatch[];
}

export interface PlaceMatch {
  id: string;
  name: string;
  kind: string;
  recommended?: boolean;
}

export interface NearbyPlace {
  id: string;
  name: string;
  kind: string;
  lat: number;
  lon: number;
  website: string | null;
  /** Suggested by a person, rather than found on the public map. */
  recommended: boolean;
}

export interface ShareLink {
  slug: string;
  mood: Mood | 'all';
  expires_at: string;
  created_at: string;
  photos: number;
}

const REASON_LABELS: Record<PrivacyReason, string> = {
  face: 'a face',
  person: 'a person',
  place: 'a building or known place',
  text: 'readable text',
};

export function describeReasons(reasons: PrivacyReason[]): string {
  return 'May show ' + reasons.map((reason) => REASON_LABELS[reason]).join(' and ');
}
