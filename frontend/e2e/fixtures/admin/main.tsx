import React from 'react'
import { createRoot } from 'react-dom/client'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { AdminConsole } from '../../../src/AdminConsole'
import { ThemeProvider } from '../../../src/theme/ThemeProvider'
import { DialogProvider } from '../../../src/dialogs/DialogProvider'
import { api, type AIUsageDashboard, type AdminAIModel, type AdminOrganization } from '../../../src/api'
import '../../../src/styles.css'
const dashboard = (patch: Partial<AIUsageDashboard> = {}): AIUsageDashboard => ({
  generated_at: '2026-08-25T12:00:00Z', timezone: 'UTC',
  range: { key: '30d', bucket: 'day', start: '2026-07-26T12:00:00Z', end: '2026-08-25T12:00:00Z', previous_start: '2026-06-26T12:00:00Z', previous_end: '2026-07-26T12:00:00Z' },
  account_view: 'platform', filters: { provider: '', model: '' },
  available_filters: { providers: ['openai'], models: ['gpt-5.6-luna'] },
  summary: { calls: 12, input_tokens: 12000, output_tokens: 3000, cached_input_tokens: 4000, billable_tokens: 11000, metered_cost_usd: '8.250000', effective_cost_per_million_tokens_usd: '750.000000' },
  previous: null,
  comparison: { calls_percent: 20, billable_tokens_percent: 10, metered_cost_percent: 25, effective_cost_percent: 5 },
  series: [{ bucket_start: '2026-08-24T00:00:00Z', provider: 'openai', calls: 12, input_tokens: 12000, output_tokens: 3000, cached_input_tokens: 4000, billable_tokens: 11000, metered_cost_usd: '8.250000' }],
  breakdowns: {
    models: [{ provider: 'openai', model: 'gpt-5.6-luna', calls: 12, billable_tokens: 11000, metered_cost_usd: '8.250000', cost_basis: 'metered' }],
    organizations: [{ id: 'org-1', name: 'Costruct Ltd', calls: 12, billable_tokens: 11000, metered_cost_usd: '8.250000' }],
  },
  budget: { monthly_budget_usd: '10.000000', month_to_date_usd: '8.250000', projected_month_end_usd: '11.200000', percent_used: 82.5, status: 'warning' },
  reconciliation: {
    applicable: true, reason: '', provider_reported_cost_usd: '9.000000', metered_covered_cost_usd: '8.250000', variance_usd: '0.750000', threshold_usd: '0.090000', drift: true,
    providers: [{ provider: 'openai', scope_id: 'proj_costruct', scope_warning: false, status: 'healthy', error: '', last_synced_at: '2026-08-25T02:00:00Z', covered_from: '2026-07-26T00:00:00Z', covered_through: '2026-08-24', provider_reported_cost_usd: '9.000000', metered_covered_cost_usd: '8.250000', variance_usd: '0.750000', threshold_usd: '0.090000', drift: true }],
    series: [{ bucket_start: '2026-08-24T00:00:00Z', provider: 'openai', reported_cost_usd: '9.000000' }],
  },
  settings: { variance_tolerance_usd: '0.010000', variance_tolerance_percent: '1.0000' },
  ...patch,
})

const model = (patch: Partial<AdminAIModel>): AdminAIModel => ({
  id: 'model-1', selection_id: 'openai:gpt-5.6-luna', source: 'platform', provider: 'openai', provider_name: 'OpenAI',
  model_name: 'gpt-5.6-luna', name: 'GPT-5.6 Luna', short_name: 'GPT-5.6 Luna', is_default: false,
  status: 'discovered', is_available: true, supported_reasoning_efforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'],
  default_reasoning_effort: 'medium', capability_source: 'openai-registry-2026-08-23', blocking_reasons: [],
  has_active_pricing: true, last_seen_at: '2026-08-23T09:00:00Z', approved_at: null, approved_by_id: null,
  ...patch,
})

const organization: AdminOrganization = {
  id: 'organization-1',
  name: 'Acme Studio',
  role: 'platform_admin',
  owner: { display_name: 'Acme Owner', email: 'owner@acme.example' },
  organization_members: 3,
  associated_users: 4,
  plan_key: 'team',
  plan_source: 'manual',
  plan_name: 'Team',
  underlying_plan_key: 'pro',
  underlying_plan_source: 'stripe',
  entitlement_override: {
    plan_key: 'team',
    reason: 'Service recovery grant',
    expires_at: '2030-10-01T12:00:00Z',
    actor_id: 'admin-1',
    created_at: '2030-09-01T12:00:00Z',
    is_active: true,
    actor: { display_name: 'Platform Admin', email: 'admin@costruct.example' },
  },
  billing: {
    status: 'active',
    mode: 'test',
    plan_key: 'pro',
    billing_cycle: 'monthly',
    cancel_at_period_end: false,
  },
  limits: { projects: null, members_per_project: null, ai_credits: null },
  usage: {
    projects: 4,
    ai_credits_consumed: 12,
    ai_credits_reserved: 2,
    credit_balance_usd: 10,
    credit_reserved_usd: 2,
  },
  created_at: '2030-01-01T12:00:00Z',
  updated_at: '2030-09-01T12:00:00Z',
}

const date='2026-09-15T12:00:00Z'
const user={id:'admin-1',display_name:'Alex Morgan',email:'alex@example.test',is_active:true,is_platform_admin:true,created_at:date,updated_at:date,associations:[{organization_id:organization.id,organization_name:organization.name,organization_role:'owner',project_roles:['editor']}]}
const users=[user,{...user,id:'user-2',display_name:'Jamie Rivera',email:'jamie@example.test',is_platform_admin:false},{...user,id:'user-3',display_name:'A very long administrator name for responsive layout verification',email:'long.administrator.name@example.test',is_active:false,is_platform_admin:false}]
const events=Array.from({length:12},(_,i)=>({id:`event-${i}`,event_type:i%2?'account.updated':'project.created',entity_type:'project',created_at:date}))
const config={configuration:{id:'ai-1',is_enabled:true,provider:'openai',model_name:'gpt-5.6-luna',support_model_name:'gpt-5.6-luna',max_credit_budget:25,allow_file_uploads:true,system_instructions:'',available_model_names:[],credential_configured:true,worker_secret_configured:true,environment_model:'gpt-5.6-luna',organization_byok_enabled:true,organization_byok_provider_types:['openai','anthropic'],custom_ai_endpoints_enabled:false,organization_ai_allowed_hosts:[],organization_ai_allowed_cidrs:[],monthly_ai_budget_usd:'100',updated_at:date},runs:{failed:2,running:1},workers:[{id:'worker-1'}],pending_proposals:2}
const provider={provider:'openai',provider_name:'OpenAI',is_active:true,is_default:true,default_model_name:'gpt-5.6-luna',support_model_name:'gpt-5.6-luna',credential_configured:true,last_test_status:'healthy',last_tested_at:date,last_refresh_at:date,updated_at:date}
const records=[{id:'record-1',name:'Design review',status:'pending',created_at:date},{id:'record-2',name:'Quarterly operations review',status:'approved',created_at:date}]
const ticket={id:'ticket-1',organization_id:organization.id,created_by_id:'user-2',assigned_to_id:null,requester_email:'jamie@example.test',subject:'Help with project access',description:'Please review access to the delivery workspace.',status:'open',priority:'normal',created_at:date,updated_at:date,resolved_at:null,events:[{id:'event-1',event_type:'created',actor_id:'user-2',actor_name:'Jamie Rivera',message:'Support request created',data:{},created_at:date}]}
const data:Record<string,unknown>={
 adminOverview:{counts:{users:24,active_users:21,organizations:6,active_subscriptions:3,failed_billing_events:1,projects:18,boards:86,pending_proposals:2,open_support_tickets:1,open_data_rights_requests:1},recent_events:events},
 adminOperationsHealth:{status:'healthy',environment:'preview',database:{status:'available',latency_ms:1.2,schema_revision:'preview'},components:{agent_worker:'healthy',scheduler:'healthy',realtime:'healthy',email:'configured',billing:'configured'},queues:{agent_queued:2,agent_active:1,mcp_active:3},workers:{online:3,stale:1,capacity:6,active_jobs:1,items:[]}},
 adminAnalyticsSummary:{days:30,total:246,events:[{event_name:'page_view',surface:'projects',count:180},{event_name:'board_opened',surface:'workspace',count:66}]},
 adminAIConfiguration:config,adminAIProviders:[provider,{...provider,provider:'anthropic',provider_name:'Anthropic',is_default:false,last_test_status:'untested'}],
 adminAIModels:[model({status:'approved'}),model({id:'model-2',name:'Model awaiting pricing',short_name:'Awaiting pricing',model_name:'model-pending',has_active_pricing:false,blocking_reasons:['Exact pricing required']})],
 adminAIOrchestrationOverrides:['intent_router','advisor','bpmn','org_chart','dbml','timeline','docs','generic_canvas'].map(role_key=>({role_key,is_enabled:false,selection_id:'',provider:'',model_name:'',reasoning_effort:null,updated_at:date})),
 adminAIUsageDashboard:dashboard(),adminAccountOrganizations:{items:[organization,{...organization,id:'org-2',name:'Northwind Regional Operations and Delivery Organisation'}],total:2,offset:0,limit:50},
 adminAccountUsers:{items:users,total:users.length,offset:0,limit:50,active_platform_admins:2},adminUsers:users,adminOrganizations:[organization],
 adminDataObjects:[{key:'users',label:'Users',columns:['id','name','status','created_at'],count:2,mutations:{create_fields:['name','status'],update_fields:['name','status'],delete_mode:'archive'}},{key:'change-proposals',label:'Governed proposals',columns:['id','name','status'],count:2,mutations:null}],
 adminDataObjectRows:{key:'users',label:'Users',columns:['id','name','status','created_at'],rows:records,total:2,offset:0,limit:50,mutations:{create_fields:['name','status'],update_fields:['name','status'],delete_mode:'archive'}},
 adminSupportTickets:[ticket],adminDataRightsRequests:[{id:'privacy-1',request_type:'export',requester_email:'jamie@example.test',due_at:date,status:'submitted',assigned_to_id:null}],
 adminBillingWebhooks:[{id:'billing-1',provider_event_id:'evt_preview',event_type:'invoice.payment_failed',status:'failed',livemode:false,event_created_at:date,attempt_count:2,last_error:'A sample diagnostic for layout review.'}]
}
const scenario=new URLSearchParams(location.search).get('state')
// This fixture cannot contact a service or change real records.
for(const key of Object.keys(api)) (api as unknown as Record<string,unknown>)[key]=async()=>{
 if(scenario==='loading') return new Promise(()=>{})
 if(scenario==='error') throw new Error('Preview request failed')
 if(!(key in data)) throw new Error('Actions are disabled in the visual preview')
 const value=data[key]
 if(scenario==='empty') {
  if(key==='adminOverview')return {...value as object,counts:Object.fromEntries(Object.keys((value as any).counts).map(key=>[key,0])),recent_events:[]}
  if(key==='adminAIUsage')return {...value as object,series:[],providers:[],models:[]}
  if(Array.isArray(value))return []
  if(value && typeof value==='object' && 'items' in value)return {...value,items:[],total:0}
  if(key==='adminDataObjectRows')return {...value as object,rows:[],total:0}
 }
 return value
}
createRoot(document.getElementById('root')!).render(<ThemeProvider><QueryClientProvider client={new QueryClient({defaultOptions:{queries:{retry:false}}})}><DialogProvider><AdminConsole currentUserId="admin-1" onBack={()=>{location.hash='admin-overview'}}/></DialogProvider></QueryClientProvider></ThemeProvider>)
