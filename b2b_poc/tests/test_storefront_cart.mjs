import test from 'node:test';
import assert from 'node:assert/strict';
import {normalizeCart,cartCount} from '../shop_static/cart.mjs';
test('cart restores only valid quantities and merges SKU lines',()=>{
 assert.deepEqual(normalizeCart([{item_id:'B',qty:2},{item_id:'A',qty:1},{item_id:'B',qty:3},{item_id:'C',qty:true},{item_id:'D',qty:-1},null]),[{item_id:'A',qty:1},{item_id:'B',qty:5}]);
 assert.equal(cartCount([{item_id:'A',qty:2},{item_id:'A',qty:3}]),5);
 assert.deepEqual(normalizeCart({}),[]);
});
test('cart caps quantities and has no client-side price authority',()=>{
 assert.deepEqual(normalizeCart([{item_id:'A',qty:40,price:1},{item_id:'A',qty:40}]),[{item_id:'A',qty:50}]);
});
