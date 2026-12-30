// Shared by the demo form and its local request handler. No network lookups.
export function dnsAddressErrors(values){
 if(!Array.isArray(values)||!values.length)return ['Добавьте хотя бы один DNS-сервер']
 const seen=new Set()
 return values.map(raw=>{
  const ip=typeof raw==='string'?raw.trim():''
  if(!ip)return 'Введите IP-адрес'
  let normalized
  if(ip.includes(':')&&/^[a-f\d:.]+$/i.test(ip)){
   try{normalized=new URL('http://['+ip+']/').hostname}catch{}
  }else if(ip.split('.').length===4&&ip.split('.').every(x=>/^(0|[1-9]\d{0,2})$/.test(x)&&Number(x)<=255))normalized=ip
  if(!normalized||['0.0.0.0','255.255.255.255','[::]'].includes(normalized))return 'Укажите IPv4 или IPv6 без порта и протокола'
  if(seen.has(normalized))return 'Этот адрес уже указан'
  seen.add(normalized)
  return ''
 })
}
