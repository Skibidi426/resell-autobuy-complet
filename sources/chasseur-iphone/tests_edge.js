const assert = require("node:assert/strict");
let receive, disconnect, opens=[],acks=[];
const noop={addListener(){}};
global.chrome={
  runtime:{onStartup:noop,connectNative:()=>({
    onMessage:{addListener(f){receive=f}},
    onDisconnect:{addListener(f){disconnect=f}},
    postMessage(id){acks.push(id)}
  })},
  action:{onClicked:noop,setBadgeText(){}},
  alarms:{onAlarm:noop,create(){}},
  tabs:{async create(x){opens.push(x);return {id:123}}}
};
require("./edge_annonces/edge.js");
(async()=>{
  for (const x of [true,42,"0","01","-9","42?x","https://invalid.invalid","9007199254740992","ready"]) await receive(x);
  assert.equal(opens.length,0);
  await receive("42");
  assert.deepEqual(opens,[{url:"https://www.vinted.fr/items/42",active:false}]);
  assert.deepEqual(acks,["42"]);
  disconnect();
  console.log("OK - mock Edge uniquement");
})();
