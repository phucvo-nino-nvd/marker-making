// Build from the repository root. Only the static allowlist is delivered to browsers.
import fs from 'node:fs'
import path from 'node:path'
const out=path.resolve(process.argv[2] || '.vercel/output')
const func=out+'/functions/api/solve.func'
fs.mkdirSync(func,{recursive:true})
fs.mkdirSync(out+'/static',{recursive:true})
function json(file,data){fs.writeFileSync(file,JSON.stringify(data,null,2))}
const screens='how-to-play|puzzle|compare|demo|timeline|checks|solver|letter'
json(out+'/config.json',{version:3,routes:[
  {src:'^/('+screens+')/$',status:308,headers:{Location:'/$1'}},
  {src:'^/('+screens+')?$',dest:'/index.html'},
  {handle:'filesystem'}
]})
json(func+'/.vc-config.json',{runtime:'nodejs22.x',handler:'solve.cjs',launcherType:'Nodejs',maxDuration:15,architecture:'x86_64'})
for (const [from,to] of [['web/solve.cjs','solve.cjs'],['solver/bin/nest','nest'],['data/train/set_000531.json','sample.json']])
  fs.copyFileSync(from,func+'/'+to)
for(const item of ['index.html','pixel-license.txt','village.png','snowman.svg','village.css','workshop.css','village.js','replay.js','workshop.js'])
  fs.copyFileSync('frontend/'+item,out+'/static/'+item)
