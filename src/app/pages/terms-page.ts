import { Component } from '@angular/core';

/** Keep the date in step with TERMS_VERSION in backend/app/accounts.py. */
@Component({
  selector: 'app-terms-page',
  template: `
    <article class="page" aria-labelledby="terms-title">
      <header>
        <p class="label">Travel Mood Map</p>
        <h1 id="terms-title">Peace and love in the internet</h1>
      </header>

      <p>
        We build this place for wonder: a trail after rain, a museum on a slow afternoon, a garden someone needs help
        watering. Come with good intent, and leave people better than you found them.
      </p>
      <h2>How the site protects that</h2>
      <ul>
        <li>Kindness is the default. Albums are private until you share them, and the site never ranks people.</li>
        <li>Photos are checked for faces, people, buildings and text before they can be shared. The check can miss things, so look at each photo too. Influencers can choose to share a photo with a warning, one by one, and need the okay of anyone recognizable in it.</li>
        <li>Traveler accounts never show a name, email or other contact detail to other people.</li>
        <li>Your live location is rounded to about 1 km before it leaves your device, and it isn’t stored. A photo’s location is read only if you ask for places near it, then discarded.</li>
        <li>Passwords are stored only as slow, salted hashes. Every request checks that your sign-in is still valid, and signing out ends it at once.</li>
        <li>Delivery addresses, private task notes and service keys are encrypted in the database.</li>
        <li>There are no ads, no trackers and no sale of your information.</li>
      </ul>

      <h2>Terms of service</h2>
      <p class="muted">In effect from December 24, 2026.</p>
      <ol>
        <li><strong>Your account.</strong> You must be at least 18 to buy, sell, or send SOL, and at least 13 to use the rest. Keep your password and wallet safe. We can’t recover a wallet.</li>
        <li><strong>Your content.</strong> Photos, products and links stay yours. You let us store and show them only as needed to run the features you use. Post only what you have the right to share.</li>
        <li><strong>Be good to each other.</strong> No harassment, hate, threats, sexual content involving minors, scams, stolen goods, illegal products, malware, or sharing someone’s private information.</li>
        <li><strong>Garden tasks.</strong> Agree on the work before you accept a bid. Tasks are arranged between the two of you, and nobody here is our employee. Meet safely and share gate codes only through private notes.</li>
        <li><strong>SOL payments.</strong> You approve every payment in your own wallet. We never hold SOL or your keys. Confirmed transactions are public and can’t be reversed.</li>
        <li><strong>Shops.</strong> The shop, not Travel Mood Map, sells to you and takes your payment through Stripe or Square. Shops must show true contact details, describe products honestly, follow the law and handle their own taxes.</li>
        <li><strong>Shipping and refunds.</strong> A shop has 7 days after payment to ship and add tracking. Otherwise the order is refunded. You can ask for your money back until 5 days after delivery. The shop or the site admin decides. This doesn’t limit your legal rights or your card’s protections.</li>
        <li><strong>Influencer pages and reels.</strong> Link only to pages you run. Videos stay on their own sites, and those sites’ rules apply.</li>
        <li><strong>Suggestions.</strong> Places, financial to-dos, car fixes and green-living tips are general information, not professional advice. Check hours, dates and safety yourself.</li>
        <li><strong>Moderation.</strong> We can remove content or close accounts that break these terms. Open orders are still honored or refunded.</li>
        <li><strong>Leaving.</strong> You can delete links, photos or your whole account at any time. Records of completed orders and payments may be kept where the law requires it.</li>
        <li><strong>No guarantees.</strong> The site is offered as it is, and may be unavailable at times. To the extent the law allows, we aren’t liable for indirect losses, or for what other people do here.</li>
        <li><strong>Changes.</strong> If these terms change in a way that matters, we’ll show the new date here before they apply.</li>
      </ol>
    </article>
  `,
  styles: `
    article {
      max-width: 46rem;
      margin-inline: auto;
    }
    ul,
    ol {
      display: grid;
      gap: var(--space-3);
      padding-left: var(--space-6);
    }
  `,
})
export class TermsPage {}
