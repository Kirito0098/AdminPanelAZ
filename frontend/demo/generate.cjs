const ts=require('typescript'),fs=require('fs'),config=ts.parseJsonConfigFileContent(ts.readConfigFile('tsconfig.json',ts.sys.readFile).config,ts.sys,'.'),prog=ts.createProgram(config.fileNames.filter(f=>!f.includes('test.')),config.options),c=prog.getTypeChecker(),out={}
function val(t,d=0){
 if(!t||d>6)return null
 if(t.isUnion())return val(t.types.find(x=>!(x.flags&(ts.TypeFlags.Undefined|ts.TypeFlags.Null))),d+1)
 if(t.isLiteral())return t.value
 if(t.flags&ts.TypeFlags.BooleanLike)return false
 if(t.flags&ts.TypeFlags.NumberLike)return 0
 if(t.flags&ts.TypeFlags.StringLike)return ''
 if(c.isArrayType(t)||c.isTupleType(t))return []
 if(!(t.flags&ts.TypeFlags.Object))return null
 const o={};for(const prop of c.getPropertiesOfType(t).slice(0,120)){if(prop.flags&(ts.SymbolFlags.Method|ts.SymbolFlags.Optional))continue;let v=val(c.getTypeOfSymbol(prop),d+1);if(v!==null)o[prop.name]=v}return o
}
for(const f of prog.getSourceFiles()){if(!/src[\\/]api[\\/]/.test(f.fileName))continue
function visit(x){if(ts.isCallExpression(x)&&x.expression.getText(f)==='apiFetch'&&x.arguments.length){
let key=x.arguments[0].getText(f).slice(1,-1).replace(/\$\{[^}]+\}/g,'~').split('?')[0].replace(/([^/])~$/,'$1')
let method=x.arguments[1]?.getText(f).match(/method:\s*['"](\w+)/)?.[1]||'GET'
if(key.startsWith('/'))out[method+' '+key]=val(c.getAwaitedType(c.getTypeAtLocation(x)))}
ts.forEachChild(x,visit)}visit(f)}
module.exports=JSON.stringify(out);console.log(Object.keys(out).length)

