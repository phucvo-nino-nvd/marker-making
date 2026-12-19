// One invocation, one private directory. Never expose the local server's shared queue.
const fs = require('node:fs/promises')
const {execFile} = require('node:child_process')
const {promisify} = require('node:util')
const path = require('node:path')
const os = require('node:os')
const run = promisify(execFile)
const threadLimit = Math.min(2, os.availableParallelism())
const secondsLimit = 5
const workerLimit = 2
let running = 0
function validate(input) {
  if (!input || input.L!==6000 || input.W!==1500 || !Array.isArray(input.pieces) ||
      !input.pieces.length || input.pieces.length>20) return false
  let area=0, count=0
  const ids = new Set()
  for (const {id,quantity,vertices:v,radius} of input.pieces) {
    if (typeof id!=='string'|| !/^[a-zA-Z0-9_-]{1,40}$/.test(id) || ids.has(id) ||
        !Number.isInteger(quantity)||quantity<1||!Array.isArray(v)||v.length<3||v.length>100||radius!==undefined) return false
    ids.add(id)
    if (!v.every(p=>Array.isArray(p)&&p.length===2&&p.every(x=>Number.isFinite(x)&&Math.abs(x)<=6000))) return false
    const pieceArea=Math.abs(v.reduce((s,[x,y],i)=>s+x*v[(i+1)%v.length][1]-y*v[(i+1)%v.length][0],0))*.5
    if(pieceArea<1) return false
    area+=quantity*pieceArea
    count+=quantity
  }
  return count<=40 && area>0 && area<=9e6 && Math.floor(9e6/area)*count<=1100
}
module.exports = async function solve(req,res){
  res.setHeader('Content-Type','application/json')
  res.setHeader('Cache-Control','private, no-store')
  const error=(code,message)=>{res.statusCode=code;res.end(JSON.stringify({error:message}))}
  if(req.method==='GET')return res.end(JSON.stringify({threadLimit,secondsLimit,workerLimit}))
  if(req.method!=='POST')return error(405,'Choose Run solver to start a search.')
  if(!req.headers['content-type']?.startsWith('application/json') || req.headers['sec-fetch-site']==='cross-site')
    return error(403,'Run this request from the atelier.')
  if(running>=workerLimit)return error(429,'Both cutting tables are busy. Try again in a few seconds.')
  let dir
  running++
  try {
    let body=req.body
    if(body===undefined){
      body=''
      req.setEncoding('utf8')
      for await(const part of req){ body+=part; if(body.length>64000)return error(413,'Choose a file under 64 KB.') }
    }
    if(typeof body==='string'||Buffer.isBuffer(body))body=JSON.parse(body)
    if(!body || JSON.stringify(body).length>64000)return error(400,'Choose a smaller input file.')
    const input=body.sample===true?require('./sample.json'):body.input
    const {seed,threads=1,seconds=5}=body
    if(!Number.isInteger(threads)||threads<1||threads>threadLimit||
       !Number.isInteger(seconds)||seconds<1||seconds>secondsLimit)
      return error(400,'Choose a valid thread count and time limit.')
    if(!Number.isInteger(seed)||seed<1||seed>999999)return error(400,'Use a seed between 1 and 999999.')
    if(!validate(input))return error(400,'Use a 6000 × 1500 mm case with up to 40 polygon pieces and 1,100 possible placements.')
    dir=await fs.mkdtemp(path.join(os.tmpdir(),'atelier-'))
    const bin=path.join(dir,'nest')
    await fs.copyFile(path.join(__dirname,'nest'),bin)
    await fs.chmod(bin,0o700)
    await fs.writeFile(path.join(dir,'case.json'),JSON.stringify(input))
    const start=Date.now()
    await run(bin,['case.json','best.json','--time-limit',String(seconds),'--threads',String(threads),'--seed',String(seed)],{
      cwd:dir,env:{RAYON_NUM_THREADS:String(threads)},timeout:seconds*1000+3500,killSignal:'SIGKILL',maxBuffer:131072
    })
    const file=path.join(dir,'best.json')
    if((await fs.stat(file)).size>3900000)return error(413,'The layout is too large. Try a smaller case.')
    const result=JSON.parse(await fs.readFile(file,'utf8'))
    res.end(JSON.stringify({result,ms:Date.now()-start,seed,threads,seconds}))
  }catch(err){
    if(err instanceof SyntaxError||err instanceof TypeError)return error(400,'Check the input JSON and try again.')
    console.error('Search failed',err.code,err.signal)
    error(502,'The search stopped before it could return a layout. Try case 531 or a different seed.')
  }finally{
    running--
    if(dir)await fs.rm(dir,{recursive:true,force:true}).catch(()=>{})
  }
}
