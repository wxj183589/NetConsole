/** Current xterm display cells only; not a transcript or raw input recorder. */
export function terminalBufferSnapshot(buffer:{length:number;getLine(index:number):{translateToString(trimRight?:boolean):string}|undefined},
  maxBytes=1024*1024,maxLines=10_000):{text:string;truncated:boolean} {
  const lines:string[]=[]
  const encoder=new TextEncoder()
  let bytes=0,index=buffer.length-1
  for(;index>=0&&lines.length<maxLines;index--){
    const line=buffer.getLine(index)
    if(!line)break
    // Already interpreted terminal cells, not raw escape sequences.
    const text=line.translateToString(true).replace(/[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/gu,'')
    const length=encoder.encode(text).length+(lines.length?1:0)
    if(bytes+length>maxBytes)break
    bytes+=length;lines.push(text)
  }
  return {text:lines.reverse().join('\n'),truncated:index>=0}
}
