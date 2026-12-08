const {JSDOM}=require('jsdom');const fs=require('fs');
const html=fs.readFileSync(require('path').join(__dirname,'wall.html'),'utf8');
let step=0;
const cam=(id,name,red,green,alerts)=>({id,name,stream:'http://bridge/'+id+'.mjpg',health:'online',frame_w:640,frame_h:360,
  tracks:red?[{x:64,y:36,w:128,h:72,color:'red',label:'Fighting'}]:(green?[{x:10,y:10,w:50,h:50,color:'green',label:'Human'}]:[]),
  green,red,alerts:alerts||[],caps:[],location:'HQ > Floor 1'});
const states=[
 {title:'Test TV',hold:3,overlay:true,sound:false,fullscreen_on_alert:true,cameras:[cam(1,'Gate',0,1),cam(2,'Lobby',0,0),cam(3,'Store',0,0),cam(4,'Yard',0,2)]},
 {title:'Test TV',hold:3,overlay:true,sound:false,fullscreen_on_alert:true,cameras:[cam(1,'Gate',0,1),cam(2,'Lobby',1,0,[{label:'Fighting',age:1}]),cam(3,'Store',0,0),cam(4,'Yard',0,2)]},
 {title:'Test TV',hold:3,overlay:true,sound:false,fullscreen_on_alert:true,cameras:[cam(1,'Gate',0,1),cam(2,'Lobby',0,0),cam(3,'Store',0,0),cam(4,'Yard',0,2)]},
];
const dom=new JSDOM(html,{runScripts:'dangerously',pretendToBeVisual:true,url:'http://localhost/cctv/wall/abc?db=x',
 beforeParse(w){
  w.fetch=(u)=>{const s=states[Math.min(step,states.length-1)];return Promise.resolve({ok:true,json:()=>Promise.resolve(s)})};
  Object.defineProperty(w.HTMLElement.prototype,'clientWidth',{get(){return 1200}});
  Object.defineProperty(w.HTMLElement.prototype,'clientHeight',{get(){return 700}});
 }});
const w=dom.window,d=w.document;
const vis=()=>[...d.querySelectorAll('.tile')].filter(t=>!t.classList.contains('hide')).map(t=>t.querySelector('.n').textContent+(t.classList.contains('red')?'[RED]':''));
const sleep=ms=>new Promise(r=>setTimeout(r,ms));
(async()=>{
 await sleep(300);
 console.log('1 normal   :',vis().join(', '),'| grid cols:',d.getElementById('grid').style.gridTemplateColumns,'| bar:',d.getElementById('cnt').textContent);
 step=1; await sleep(1900);
 console.log('2 red mark :',vis().join(', '),'| grid:',d.getElementById('grid').style.gridTemplateColumns,'x',d.getElementById('grid').style.gridTemplateRows);
 const red=d.querySelector('.tile.red');
 console.log('  banner   :',red&&red.querySelector('.banner').textContent);
 console.log('  red boxes:',d.querySelectorAll('.tile.red .box.red').length,'| green boxes on grid cams:',d.querySelectorAll('.box:not(.red)').length);
 step=2; await sleep(1900);
 console.log('3 clear<hold:',vis().join(', '));
 await sleep(3500);
 console.log('4 after hold:',vis().join(', '),'| grid cols:',d.getElementById('grid').style.gridTemplateColumns);
 process.exit(0);
})();
