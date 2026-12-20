import { defineConfig } from '@playwright/test'
import base from './playwright.dbml-notes.config'
export default defineConfig({ ...base, testMatch: 'dbml-order.spec.ts' })
