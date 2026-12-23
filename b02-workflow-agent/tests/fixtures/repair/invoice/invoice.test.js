const test = require('node:test')
const assert = require('node:assert/strict')
test('invoice totals', async ()=>{
  for(const [input,total] of [[0,0],[100,120],[3.5,4.2]]){
    const response = await fetch('http://127.0.0.1:8090/?v='+input)
    assert.equal(await response.text(), String(total))
  }
})
