export interface StockItem {
  key: string
  label: string
  category: string
  glyph: string
}

const STOCK_ITEM_GROUPS = [
  ['Compute', '◈', ['server', 'container', 'kubernetes', 'vm', 'function', 'microservice', 'cpu', 'memory']],
  ['Network', '⌘', ['router', 'switch', 'firewall', 'load-balancer', 'gateway', 'proxy', 'dns', 'cdn', 'wifi', 'network', 'vpn', 'globe']],
  ['Data & storage', '▤', ['database', 'cache', 'table', 'bucket', 'disk', 'archive', 'file', 'folder']],
  ['Messaging', '⇄', ['queue', 'event-bus', 'stream', 'webhook', 'bell', 'alert', 'chat', 'mail', 'feed']],
  ['Devices & monitoring', '▣', ['browser', 'desktop', 'laptop', 'phone', 'tablet', 'gauge', 'chart', 'logs', 'dashboard']],
  ['Development', '</>', ['git', 'repo', 'pipeline', 'package', 'terminal', 'code', 'gear', 'rocket', 'bug']],
  ['AI & discovery', '✦', ['bot', 'neural', 'search']],
  ['Security', '◇', ['lock', 'key', 'shield', 'vault', 'certificate', 'fingerprint']],
  ['People & places', '◎', ['user', 'users', 'id-badge', 'cloud', 'datacenter', 'location']],
  ['Planning & actions', '✓', ['calendar', 'clock', 'sync', 'upload', 'download', 'link', 'tag', 'flag', 'toggle', 'filter', 'workflow', 'decision', 'bolt', 'check', 'star', 'heart']],
] as const

const displayLabel = (key: string) => key
  .replace(/-/g, ' ')
  .replace(/\b\w/g, (letter) => letter.toUpperCase())

/** The stock-object catalogue shared with Costruct's Sketch Lab. */
export const STOCK_ITEMS: StockItem[] = STOCK_ITEM_GROUPS.flatMap(([category, glyph, keys]) => (
  keys.map((key) => ({ key, label: displayLabel(key), category, glyph }))
))
