import { describe, expect, it } from 'vitest'
import { parseDbml } from './domain'
import { dbmlSchemaToDatabricksDdl } from './databricksExport'

describe('Databricks export', () => {
  it('exports qualified Delta tables, types, defaults, and relationship annotations', async () => {
    const schema = await parseDbml(`
      Table sales.orders {
        id bigint [pk, increment]
        payload json [not null]
        total decimal(12,2) [default: 0]
      }
      Table sales.items { order_id bigint }
      Ref: sales.items.order_id > sales.orders.id [delete: cascade]
    `)
    const ddl = dbmlSchemaToDatabricksDdl(schema)
    expect(ddl).toContain('CREATE TABLE `sales`.`orders`')
    expect(ddl).toContain('`payload` VARIANT NOT NULL')
    expect(ddl).toContain('DECIMAL(12,2) DEFAULT 0')
    expect(ddl).toContain('USING DELTA')
    expect(ddl).toContain('ON DELETE cascade')
  })
})
