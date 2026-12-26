import { Role } from './session';

export interface TourStep {
  /** The page to be on, as an address without the #. Empty is the gallery. */
  page: string;
  /** The part of the page to point at. */
  target: string;
  text: string;
}

const LAST: TourStep = {
  page: '',
  target: '',
  text: 'That’s it. I’ll wander along the bottom, and on the albums you share. Click me to see the links you’ve opened, or to hide me.',
};
const GALLERY: TourStep = { page: '', target: 'upload', text: 'Add photos here, then share an album with a link. You can make 5 links an hour.' };
const LINKS: TourStep = { page: '', target: 'links', text: 'Every link you share stays here until you delete it or it expires. Deleting one deletes the shared album too.' };
const ICON: TourStep = { page: 'account', target: 'icon', text: 'Change your icon here. I’ll be rebuilt to look like it.' };

export const TOURS: Record<Exclude<Role, 'admin'>, TourStep[]> = {
  nft: [
    ICON,
    { page: 'tasks', target: 'post-task', text: 'Post a garden task here. Leave instructions, and keep the address in private notes.' },
    { page: 'tasks', target: 'bids', text: 'Bid on other people’s tasks, or accept a bid on yours. Bids go from 0.0025 to 1 SOL.' },
    { page: 'tasks', target: 'sol-log', text: 'Your wallet approves each payment. Once Solana confirms it, it’s logged here.' },
    GALLERY,
    LAST,
  ],
  craft: [
    { page: 'shop', target: 'products', text: 'Add your products here, each with a photo and a price.' },
    { page: 'shop', target: 'payments', text: 'Connect Stripe or Square here so customers can buy.' },
    { page: 'shop', target: 'invoices', text: 'Paid orders land here. Add tracking within 7 days, or the customer is refunded.' },
    { page: 'shop', target: 'shop-link', text: 'This is the page to share. Your products also show on albums you share.' },
    ICON,
    LAST,
  ],
  influencer: [
    { page: 'socials', target: 'socials', text: 'Add your social pages. Their previews show at the top of every album you share.' },
    { page: 'socials', target: 'reels', text: 'Add single reels here. Visitors flip through them at the bottom of your albums.' },
    GALLERY,
    LINKS,
    LAST,
  ],
  regular: [
    GALLERY,
    { page: '', target: 'nearby', text: 'Find parks and museums near you, or follow your route and I’ll keep the list fresh.' },
    { page: 'lists', target: 'auto', text: 'Keep your car’s history, yearly money to-dos and green-living tips here.' },
    { page: '', target: 'purchases', text: 'Things you buy show up here. Confirm they arrived, or ask for your money back.' },
    LINKS,
    LAST,
  ],
};
