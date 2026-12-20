import { describe, expect, it } from 'vitest'
import { buildBpmnImportCatalog } from './bpmnImportCatalog'

const root = `<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" targetNamespace="urn:root"><import namespace="urn:types" location="schemas/types.xsd" importType="http://www.w3.org/2001/XMLSchema"/></definitions>`
const types = `<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:types"><xsd:include schemaLocation="common.xsd"/></xsd:schema>`
const common = `<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:types"><xsd:simpleType name="Code"><xsd:restriction base="xsd:string"/></xsd:simpleType></xsd:schema>`

describe('buildBpmnImportCatalog', () => {
  it('binds a transitive catalog to the exact declared and resolved locations', () => {
    expect(buildBpmnImportCatalog(root, [
      { name: 'types.xsd', xml: types },
      { name: 'common.xsd', xml: common },
    ])).toEqual([
      { namespace: 'urn:types', location: 'schemas/types.xsd', xml: types },
      { namespace: 'urn:types', location: 'schemas/common.xsd', xml: common },
    ])
  })

  it('fails closed for ambiguous and unreachable attachments', () => {
    expect(() => buildBpmnImportCatalog(root, [
      { name: 'types.xsd', xml: types },
      { name: 'types.xsd', xml: types },
    ])).toThrow('matches more than one')
    expect(() => buildBpmnImportCatalog(root, [
      { name: 'types.xsd', xml: types },
      { name: 'common.xsd', xml: common },
      { name: 'unused.xsd', xml: common },
    ])).toThrow('not reachable')
  })

  it('makes the current no-targetNamespace limitation explicit', () => {
    expect(() => buildBpmnImportCatalog(root, [{
      name: 'types.xsd', xml: '<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema"/>',
    }])).toThrow('No-namespace and chameleon')
  })

  it('counts repeated location aliases as transmitted catalog bytes', () => {
    const aliasRoot = `<definitions xmlns="http://www.omg.org/spec/BPMN/20100524/MODEL" targetNamespace="urn:root"><import namespace="urn:types" location="first/types.xsd" importType="http://www.w3.org/2001/XMLSchema"/><import namespace="urn:types" location="second/types.xsd" importType="http://www.w3.org/2001/XMLSchema"/></definitions>`
    const large = `<xsd:schema xmlns:xsd="http://www.w3.org/2001/XMLSchema" targetNamespace="urn:types"><xsd:annotation><xsd:documentation>${'x'.repeat(1_100_000)}</xsd:documentation></xsd:annotation></xsd:schema>`
    expect(() => buildBpmnImportCatalog(aliasRoot, [{ name: 'types.xsd', xml: large }])).toThrow('catalog exceeds 2 MB')
  })
})
