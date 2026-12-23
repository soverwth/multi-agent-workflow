const http = require('node:http')
const rate = require('rates')
function subtotal(value) { return Math.round(value * (1+rate)*100)/100 }
function calculate(value) { return subtotal(value) }
http.createServer((req,res)=>{
  const amount=Number(new URL(req.url,'http://localhost').searchParams.get('v'))
  res.end(String(calculate(amount)))
}).listen(8090,'127.0.0.1')
