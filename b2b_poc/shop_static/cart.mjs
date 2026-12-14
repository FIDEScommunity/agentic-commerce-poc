export function normalizeCart(value){
 if(!Array.isArray(value))return [];
 const quantities=new Map();
 for(const line of value){if(!line||typeof line.item_id!=='string'||!line.item_id.length||line.item_id.length>120||!Number.isInteger(line.qty)||line.qty<1||line.qty>50)continue;quantities.set(line.item_id,Math.min(50,(quantities.get(line.item_id)||0)+line.qty));}
 return [...quantities].sort(([a],[b])=>a.localeCompare(b)).map(([item_id,qty])=>({item_id,qty})).slice(0,40);
}
export function cartCount(lines){return normalizeCart(lines).reduce((n,line)=>n+line.qty,0);}
