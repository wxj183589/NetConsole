export function saveVerifiedNativeFile(args:{
  destination:string;isCurrent:()=>boolean;maxBytes:number;openResponse:()=>Promise<Response>
}):Promise<'saved'|'exists'|'failed'>
