// Reuse the panel's form state, validation and async submission, replacing only the view.
module.exports=(source,view)=>{
 const start=source.indexOf('<DialogContent'),end=source.indexOf('</DialogContent>',start)
 if(start<0||end<0)throw Error('CreateClientDialog markup changed')
 const [imports,body]=view.split('// FORM VIEW')
 return imports+source.slice(0,start)+body+source.slice(end)
}
