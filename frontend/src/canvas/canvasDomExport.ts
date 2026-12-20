/** Rasterize the HTML content that accompanies the WebGL canvas (timeline
 * headers and tables). All styles and fonts are embedded so the export cannot
 * silently lose browser-only content or depend on the viewer's stylesheet. */
export async function canvasDomOverlayPng(element: HTMLElement, width: number, height: number, resolution: number): Promise<Blob> {
  const clone=element.cloneNode(true) as HTMLElement
  const original=[element,...element.querySelectorAll<HTMLElement>('*')]
  const copied=[clone,...clone.querySelectorAll<HTMLElement>('*')]
  for(let index=0;index<original.length;index++) {
    const source=original[index], target=copied[index], style=getComputedStyle(source)
    for(const property of Array.from(style)) target.style.setProperty(property,style.getPropertyValue(property),style.getPropertyPriority(property))
    // Preserve intrinsic flex sizing: the resolved width has already shrunk,
    // so using it as a new flex basis shrinks labels a second time.
    if(source.parentElement && getComputedStyle(source.parentElement).display.includes('flex') && !source.style.width) target.style.width='auto'
    if(source instanceof HTMLSelectElement && target instanceof HTMLSelectElement) {
      for(let option=0;option<source.options.length;option++) {
        if(source.options[option].selected) target.options[option].setAttribute('selected','selected')
        else target.options[option].removeAttribute('selected')
      }
    }
    if(source instanceof HTMLTextAreaElement && target instanceof HTMLTextAreaElement) target.textContent=source.value
    if(source instanceof HTMLInputElement && target instanceof HTMLInputElement) {target.setAttribute('value',source.value);if(source.checked)target.setAttribute('checked','checked')}
    if(source instanceof HTMLImageElement && target instanceof HTMLImageElement && source.src && !source.src.startsWith('data:')) {
      const response=await fetch(source.currentSrc || source.src)
      if(!response.ok)throw new Error('A timeline image could not be loaded for export.')
      target.src=await blobDataUrl(await response.blob())
    }
    // Serialized HTML has no scroll state. Materialize a scroller's offset in
    // its children while retaining its viewport clipping.
    if(source.scrollTop || source.scrollLeft) {
      target.style.overflow='hidden'
      for(const child of Array.from(target.children) as HTMLElement[]) child.style.transform=`translate(${-source.scrollLeft}px,${-source.scrollTop}px) ${child.style.transform==='none'?'':child.style.transform}`
    }
  }
  clone.style.position='relative';clone.style.left='0';clone.style.top='0';clone.style.width=`${width}px`;clone.style.height=`${height}px`;clone.style.transform='none'
  const fontResponse=await fetch('/fonts/archivo-latin.woff2')
  if(!fontResponse.ok)throw new Error('The canvas font could not be loaded for export.')
  const font=await blobDataUrl(await fontResponse.blob())
  const fontStyle=document.createElement('style');fontStyle.textContent=`@font-face{font-family:Archivo;src:url('${font}') format('woff2');font-style:normal;font-weight:400 700}`;clone.prepend(fontStyle)
  const html=new XMLSerializer().serializeToString(clone)
  const svg=`<svg xmlns="http://www.w3.org/2000/svg" width="${Math.ceil(width*resolution)}" height="${Math.ceil(height*resolution)}" viewBox="0 0 ${width} ${height}"><style>@font-face{font-family:Archivo;src:url('${font}') format('woff2');font-style:normal;font-weight:400 700}</style><foreignObject width="${width}" height="${height}">${html}</foreignObject></svg>`
  const image=new Image();image.src=`data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`
  await image.decode()
  const canvas=document.createElement('canvas');canvas.width=Math.ceil(width*resolution);canvas.height=Math.ceil(height*resolution)
  const context=canvas.getContext('2d');if(!context)throw new Error('Timeline export rendering is unavailable.')
  context.drawImage(image,0,0,canvas.width,canvas.height)
  return await new Promise<Blob>((resolve,reject)=>canvas.toBlob(blob=>blob?resolve(blob):reject(new Error('The timeline image could not be encoded.')),'image/png'))
}

export function blobDataUrl(blob:Blob):Promise<string> {
  return new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(String(reader.result));reader.onerror=()=>reject(new Error('The canvas image could not be read.'));reader.readAsDataURL(blob)})
}

export async function compositeCanvasOverlay(base:Blob,overlay:Blob):Promise<Blob> {
  const [background,foreground]=await Promise.all([createImageBitmap(base),createImageBitmap(overlay)])
  try {
    const canvas=document.createElement('canvas');canvas.width=background.width;canvas.height=background.height
    const context=canvas.getContext('2d');if(!context)throw new Error('Canvas export compositing is unavailable.')
    context.drawImage(background,0,0);context.drawImage(foreground,0,0,canvas.width,canvas.height)
    return await new Promise<Blob>((resolve,reject)=>canvas.toBlob(blob=>blob?resolve(blob):reject(new Error('The canvas image could not be encoded.')),'image/png'))
  } finally {background.close();foreground.close()}
}
