// Every algo the hub shows (src/algos). One entry per algo: the Algos home lists them, #/algos/:slug opens the shared
// algo page template on them. A positional algo (Strategy Lab, later) is one more entry with category 'positional':
// no UI change needed. Individual algos are never in the sidebar.
import { lazy, type ComponentType, type LazyExoticComponent } from 'react';
import type { AlgoCategory } from './routes';

export interface AlgoEntry {
  slug: string; // URL and API key: #/algos/<slug>, /api/algos/<slug>/...
  name: string;
  category: AlgoCategory;
  description: string; // one line on the card
  instruments: string;
  strategyName: string; // its paper strategy ("OI Breakout Algo"): the card's P&L and the Strategies page link
  rulesDoc: string; // docs/strategies/<rulesDoc>.md (the Rules tab)
  overview: LazyExoticComponent<ComponentType>; // the algo's own Overview panel
}

export const ALGOS: AlgoEntry[] = [
  {
    slug: 'oi-breakout',
    name: 'OI Breakout Algo',
    category: 'intraday',
    description: 'Breakouts and range bounces at the 09:30 OI support / resistance levels, confirmed by OI filters.',
    instruments: 'NIFTY, BANKNIFTY options',
    strategyName: 'OI Breakout Algo',
    rulesDoc: 'oi-breakout',
    overview: lazy(() => import('./oi-breakout/Overview')),
  },
  {
    slug: 'orb',
    name: 'ORB Algo',
    category: 'intraday',
    description: 'Opening range breakouts on 1-minute closes: 60m Breakout, 30m Retest and 5m Reversal, exit 15:25.',
    instruments: 'NIFTY options (1 ITM)',
    strategyName: 'ORB Algo',
    rulesDoc: 'orb',
    overview: lazy(() => import('./orb/Overview')),
  },
  {
    slug: 'orb-quick',
    name: 'ORB Quick',
    category: 'intraday',
    description: '15-min opening range break on 1-minute closes; premium target +20 / stop −10; one reversal after a stop.',
    instruments: 'NIFTY options (1 ITM, 4 lots)',
    strategyName: 'ORB Quick',
    rulesDoc: 'orb-quick',
    overview: lazy(() => import('./orb-quick/Overview')),
  },
  {
    slug: 'trending-oi',
    name: 'Trending OI Algo',
    category: 'intraday',
    description: 'Trending OI direction, pullbacks to Supertrend / VWAP, adds, partial exits at OI levels.',
    instruments: 'NIFTY options (1 ITM)',
    strategyName: 'Trending OI Algo',
    rulesDoc: 'trending-oi-algo',
    overview: lazy(() => import('./trending-oi/Overview')),
  },
  {
    slug: 'trending-oi-tight',
    name: 'Trending OI – Tight Exits',
    category: 'intraday',
    description: 'Trending OI entries with tight exits: premium stop, risk sizing, profit-lock ladder, 1R partial, premium trail, time / day / week stops.',
    instruments: 'NIFTY options (1 ITM, risk-sized)',
    strategyName: 'Trending OI Algo – Tight Exits',
    rulesDoc: 'trending-oi-algo-tight',
    overview: lazy(() => import('./trending-oi-tight/Overview')),
  },
];

export const ALGO_SLUGS = ALGOS.map((a) => a.slug);
export const algoBySlug = (slug: string) => ALGOS.find((a) => a.slug === slug);
export const algosIn = (category: AlgoCategory | 'all') => ALGOS.filter((a) => category === 'all' || a.category === category);
