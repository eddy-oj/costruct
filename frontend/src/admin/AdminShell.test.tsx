import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { AdminShell, AdminViewStateProvider, useAdminDraft, useAdminLocation, type AdminGroup } from './AdminShell'
const groups:AdminGroup[]=[{label:'Overview',pages:[{id:'overview',label:'Overview',description:'Summary'}]},{label:'Settings',pages:[{id:'settings',label:'Settings',description:'Configure'}]}]
function Harness(){
 const {page,navigate}=useAdminLocation(groups,{legacy:'settings'})
 const draft=useAdminDraft()
 return <AdminShell brand="Costruct" groups={groups} page={page} navigate={navigate} onBack={()=>{}}>{page==='settings'&&<form {...draft.draftProps}><label>Setting<input defaultValue="Saved" /></label><button type="button" onClick={draft.markClean}>Save fixture</button></form>}</AdminShell>
}
beforeEach(()=>{vi.stubGlobal('matchMedia',vi.fn(()=>({matches:false,addEventListener:vi.fn(),removeEventListener:vi.fn()})))})
afterEach(()=>{cleanup();vi.restoreAllMocks();vi.unstubAllGlobals();history.replaceState({},'','/admin')})
it('resolves legacy deep links and guards dirty navigation until saved',()=>{
 history.replaceState({},'','/admin#legacy')
 render(<AdminViewStateProvider><Harness/></AdminViewStateProvider>)
 expect(screen.getByRole('heading',{level:1})).toHaveTextContent('Settings')
 fireEvent.change(screen.getByLabelText('Setting'),{target:{value:'Draft'}})
 const confirm=vi.spyOn(window,'confirm').mockReturnValue(false)
 fireEvent.click(screen.getByRole('link',{name:'Overview'}))
 expect(confirm).toHaveBeenCalled();expect(screen.getByLabelText('Setting')).toHaveValue('Draft')
 fireEvent.click(screen.getByRole('button',{name:'Save fixture'}))
 fireEvent.click(screen.getByRole('link',{name:'Overview'}))
 expect(location.hash).toBe('#overview');expect(screen.queryByLabelText('Setting')).not.toBeInTheDocument()
})
it('traps focus in the mobile navigation and restores it on Escape',async()=>{
 render(<Harness/>)
 const opener=screen.getByRole('button',{name:'☰ Sections'})
 fireEvent.click(opener)
 const close=screen.getByRole('button',{name:'Close sections'})
 expect(close).toHaveFocus()
 fireEvent.keyDown(window,{key:'Tab',shiftKey:true})
 expect(screen.getByRole('button',{name:'← Back to projects'})).toHaveFocus()
 fireEvent.keyDown(window,{key:'Escape'})
 expect(screen.queryByRole('dialog')).not.toBeInTheDocument();await waitFor(()=>expect(opener).toHaveFocus())
})
it('updates the selected view when browser history changes',()=>{
 render(<Harness/>)
 act(()=>{history.replaceState({},'','/admin#settings');window.dispatchEvent(new PopStateEvent('popstate'))})
 expect(screen.getByRole('heading',{level:1})).toHaveTextContent('Settings')
 expect(screen.getByRole('link',{name:'Settings'})).toHaveAttribute('aria-current','page')
})
