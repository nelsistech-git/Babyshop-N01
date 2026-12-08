const {JSDOM}=require('jsdom');const fs=require('fs');
const html=fs.readFileSync('wall.html','utf8');
const ai=(o)=>Object.assign({state:'running',counts:{human:2,vehicle:1},people_now:2,caps:['People','ANPR'],today:41,today_red:3,
 events:[{label:'Fighting',det:'human',red:true,who:'',conf:91,n:3,age:4},{label:'Vehicle',det:'vehicle',red:false,who:'',conf:88,n:1,age:20}],
 people:['Rahim Uddin'],plates:[{plate:'DHAKA-12-3456',kind:'white Toyota',speed:32,ok:true,age:50}],footfall:{in:10,out:4,inside:6},queue:null},o||{});
const cam=(id,name,red)=>({id,name,stream:'http://b/'+id,health:'online',frame_w:640,frame_h:360,
 tracks:[{x:64,y:36,w:128,h:72,color:red?'red':'green',label:'Human',det:'human'}],green:red?0:2,red:red?1:0,alerts:red?[{label:'Fighting',age:1}]:[],caps:[],location:'HQ',ai:ai()});
let layout='panel',redCam=0;
const st=()=>({title:'Test TV',hold:3,overlay:true,sound:false,fullscreen_on_alert:true,layout,cameras:[1,2,3,4].map(i=>cam(i,'Cam'+i,i===redCam))});
const dom=new JSDOM(html,{runScripts:'dangerously',pretendToBeVisual:true,url:'http://localhost/cctv/wall/abc?db=x',
 beforeParse(w){w.fetch=()=>Promise.resolve({ok:true,json:()=>Promise.resolve(st())});
 Object.defineProperty(w.HTMLElement.prototype,'clientWidth',{get(){return 1200}});
 Object.defineProperty(w.HTMLElement.prototype,'clientHeight',{get(){return 700}});}});
const w=dom.window,d=w.document,sleep=ms=>new Promise(r=>setTimeout(r,ms));
const vis=()=>[...d.querySelectorAll('.tile')].filter(t=>!t.classList.contains('hide')).map(t=>t.querySelector('.n').textContent+(t.classList.contains('red')?'[RED]':''));
(async()=>{
 w.onerror=e=>console.log('JS ERROR',e);
 await sleep(400);
 console.log('panel tiles:',vis().join(','),'| sides:',d.querySelectorAll('.side').length,'| grid:',d.getElementById('grid').style.gridTemplateColumns);
 const s=d.querySelector('.side');console.log('side text:',s.textContent.replace(/\s+/g,' ').slice(0,260));
 d.querySelectorAll('.head')[1].click();console.log('pinned:',vis().join(','),'| hint:',d.getElementById('hint').textContent);
 d.querySelectorAll('.head')[1].click();console.log('unpinned:',vis().join(','));
 redCam=3;await sleep(1900);console.log('red:',vis().join(','),'| side kept:',!!d.querySelector('.tile.red .side'));
 redCam=0;await sleep(4200);console.log('after hold:',vis().join(','));
 layout='grid';await sleep(1900);console.log('grid layout sides:',d.querySelectorAll('.side').length,'tiles:',vis().length);
 process.exit(0)})();
