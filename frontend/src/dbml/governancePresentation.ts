import type { DbmlTableGovernance } from './domain'

export interface GovernanceBadgePresentation {
  label: string
  color: string
  iconPath: string
}

export const DATA_CATEGORY_PRESENTATION: Record<DbmlTableGovernance['data_category'], GovernanceBadgePresentation> = {
  reference: { label: 'Reference', color: '#60a5fa', iconPath: 'M3 5.5A3.5 3.5 0 0 1 6.5 2H11v17H6.5A3.5 3.5 0 0 0 3 22V5.5ZM21 5.5A3.5 3.5 0 0 0 17.5 2H13v17h4.5A3.5 3.5 0 0 1 21 22V5.5Z' },
  master: { label: 'Master data', color: '#a78bfa', iconPath: 'M4 5c0-1.66 3.58-3 8-3s8 1.34 8 3-3.58 3-8 3-8-1.34-8-3Zm0 0v7c0 1.66 3.58 3 8 3s8-1.34 8-3V5M4 12v7c0 1.66 3.58 3 8 3s8-1.34 8-3v-7' },
  configuration: { label: 'Configuration', color: '#22d3ee', iconPath: 'M4 7h10M18 7h2M4 17h2M10 17h10M14 4v6M6 14v6' },
  transaction: { label: 'Transactions', color: '#fbbf24', iconPath: 'M4 7h14l-3-3m3 3-3 3M20 17H6l3 3m-3-3 3-3' },
  evidence: { label: 'Evidence', color: '#34d399', iconPath: 'M11 19a8 8 0 1 1 0-16 8 8 0 0 1 0 16Zm6-2 4 4' },
  derived: { label: 'Calculated data', color: '#f472b6', iconPath: 'M18 5H6l6 7-6 7h12' },
  operational_metadata: { label: 'Service activity', color: '#94a3b8', iconPath: 'M3 12h4l2-6 4 12 2-6h6' },
}

export const SENSITIVITY_PRESENTATION: Record<DbmlTableGovernance['classification'], GovernanceBadgePresentation> = {
  public: { label: 'Public', color: '#34d399', iconPath: 'M12 22a10 10 0 1 0 0-20 10 10 0 0 0 0 20ZM2 12h20M12 2c3 3 4 6.33 4 10s-1 7-4 10c-3-3-4-6.33-4-10s1-7 4-10Z' },
  internal: { label: 'Internal', color: '#60a5fa', iconPath: 'M4 21V7l8-4 8 4v14M8 10h2M14 10h2M8 14h2M14 14h2M9 21v-3h6v3' },
  confidential: { label: 'Confidential', color: '#ef4444', iconPath: 'M6 10V7a6 6 0 0 1 12 0v3M5 10h14v11H5V10Zm7 4v3' },
  pii: { label: 'Personal data', color: '#fb923c', iconPath: 'M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8ZM5 21a7 7 0 0 1 14 0' },
  payroll: { label: 'Payroll', color: '#f472b6', iconPath: 'M3 6h18v12H3V6Zm4 4h.01M17 14h.01M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6Z' },
  'financial-sensitive': { label: 'Sensitive financial data', color: '#fb7185', iconPath: 'M3 5h18v14H3V5Zm0 5h18M7 15h3' },
  'clinical-regulated': { label: 'Health data', color: '#fb7185', iconPath: 'M12 21S3 15.5 3 9.5A4.5 4.5 0 0 1 11 6.7L12 8l1-1.3a4.5 4.5 0 0 1 8 2.8C21 15.5 12 21 12 21Zm-5-9h3l1-2 2 4 1-2h3' },
  'scientific-restricted': { label: 'Restricted research', color: '#c084fc', iconPath: 'M9 3h6M10 3v6l-5 9a2 2 0 0 0 1.75 3h10.5A2 2 0 0 0 19 18l-5-9V3M8 14h8' },
  secret: { label: 'Secret', color: '#dc2626', iconPath: 'M12 2l8 4v6c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6l8-4Zm-3 11h6v4H9v-4Zm1-1v-1a2 2 0 0 1 4 0v1' },
}

export const metadataLabel = (value: string) => ({
  client_cell: 'Client workspace', client_cells_only: 'Client workspaces only',
  platform: 'Platform', provider: 'Service provider', provider_only: 'Service provider only',
  platform_only: 'Platform only', all_cells: 'All workspaces', supervisory_only: 'Supervisory service only',
  external_standard: 'External standard', external_system: 'External system', mixed: 'Multiple sources',
  none: 'None', signed_snapshot: 'Verified snapshot', external_party_projection: 'Selected data for an external party',
  aggregated_or_masked: 'Summarised or masked data', filtered_rows: 'Selected records', filtered_rows_and_columns: 'Selected records and fields',
  signed_api: 'Verified API', transactional_outbox: 'Queued change events', database_table_replication: 'Database replication', controlled_file_transfer: 'Controlled file transfer',
  read_only_projection: 'Read-only copy', authoritative_local: 'Managed here', namespaced_extension: 'Local additions', derived_rebuildable: 'Can be recalculated',
  allowlisted_metadata_only: 'Approved information only', aggregated_metadata_only: 'Summaries only',
}[value] || value.replace(/[_-]/g, ' ').replace(/^./, (letter) => letter.toUpperCase()))

export function governanceBadges(governance?: DbmlTableGovernance | null, effectiveClassification?: string) {
  if (!governance) return []
  const category = DATA_CATEGORY_PRESENTATION[governance.data_category]
  const sensitivity = SENSITIVITY_PRESENTATION[(effectiveClassification || governance.classification) as DbmlTableGovernance['classification']] || SENSITIVITY_PRESENTATION[governance.classification]
  return [category, sensitivity].filter(Boolean)
}

export function governanceDetailsText(governance?: DbmlTableGovernance | null, effectiveClassification?: string) {
  if (!governance) return 'TABLE METADATA\nNo labels yet. Open Table metadata to describe this data.'
  const [category, sensitivity] = governanceBadges(governance, effectiveClassification)
  return `PROPOSED TABLE METADATA\nData category: ${category.label}\nSensitivity: ${sensitivity.label}\nRetention policy name: ${governance.retention_policy_key}\n\nProposed labels. The retention schedule needs review.`
}
