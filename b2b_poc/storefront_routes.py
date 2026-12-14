"""Local guest checkout routes; cookie-owned orders and strict mutation boundary."""
import secrets
from uuid import UUID
from fastapi import APIRouter,HTTPException,Request
from fastapi.responses import JSONResponse,RedirectResponse
from pydantic import BaseModel,ConfigDict,Field,field_validator
from b2b_poc import storefront as s

class Strict(BaseModel):model_config=ConfigDict(extra='forbid')
class CartLine(Strict):
    item_id:str=Field(min_length=1,max_length=120)
    qty:int=Field(strict=True,ge=1,le=50)
class Cart(Strict):lines:list[CartLine]=Field(min_length=1,max_length=40)
class Customer(Strict):
    name:str=Field(min_length=2,max_length=100)
    company:str=Field(default='',max_length=100)
    address:str=Field(min_length=5,max_length=250)
    country:str=Field(default='NL',pattern='^(NL|DE)$')
    @field_validator('name','address')
    @classmethod
    def nonblank(cls,value):
        if len(value.strip())<2:raise ValueError('Naam en adres zijn verplicht / Name and address required')
        return value.strip()
class Purchase(Strict):
    quote_id:UUID
    attempt:UUID
    customer:Customer
    confirmed:bool=Field(default=False,strict=True)

def mid(slug):
    if slug not in s.SLUGS:raise HTTPException(404,'Unknown shop')
    return s.SLUGS[slug]
def mutate(request):
    origin=request.headers.get('origin')
    if origin not in ('http://localhost:5180','http://127.0.0.1:5180') or request.headers.get('x-shop-action')!='1':raise HTTPException(403,'Webshop origin or action header rejected')
    return origin
def owner(request):
    token=request.cookies.get('office-store-guest','')
    if not 30<=len(token)<=100:raise HTTPException(401,'Open de winkelmand opnieuw / Reopen cart')
    return s.owner(token)
def order(slug,id,request):
    try:return s.read(id,mid(slug),owner(request))
    except ValueError:raise HTTPException(404,'Bestelling niet gevonden / Order not found') from None

def install(app):
    router=APIRouter()
    @router.post('/api/shops/{slug}/session')
    def session(slug:str,request:Request):
        mid(slug);mutate(request)
        token=request.cookies.get('office-store-guest','')
        if not 30<=len(token)<=100:token=secrets.token_urlsafe(32)
        response=JSONResponse({'ok':True})
        response.set_cookie('office-store-guest',token,httponly=True,samesite='lax',path='/api/shops/'+slug,max_age=90*24*3600)
        return response
    @router.post('/api/shops/{slug}/quote')
    def quote(slug:str,body:Cart,request:Request):
        mid(slug);mutate(request)
        return s.quote(slug,owner(request),[l.model_dump() for l in body.lines])
    @router.post('/api/shops/{slug}/orders')
    def create(slug:str,body:Purchase,request:Request):
        mid(slug);origin=mutate(request)
        if not body.confirmed:raise HTTPException(400,'Bevestig de testbestelling / Confirm test order')
        return s.create(slug,owner(request),str(body.quote_id),str(body.attempt),body.customer.model_dump(),origin)
    @router.get('/api/shops/{slug}/checkout-attempts/{attempt}')
    def recover(slug:str,attempt:UUID,request:Request):
        merchant=mid(slug);who=owner(request);s.init()
        with s.db() as c:row=c.execute('SELECT data FROM storefront_orders WHERE merchant=? AND owner=? AND attempt=?',(merchant,who,str(attempt))).fetchone()
        if row is None:raise HTTPException(404,'No checkout attempt')
        import json
        return s.public(json.loads(row['data']))
    @router.get('/api/shops/{slug}/orders/{id}')
    def status(slug:str,id:str,request:Request):
        o=order(slug,id,request)
        return s.refresh(o['id'],o['merchant_id'],owner(request))
    @router.post('/api/shops/{slug}/orders/{id}/checkout')
    def retry(slug:str,id:str,request:Request):
        mutate(request);o=order(slug,id,request)
        return s.checkout(o['id'],o['merchant_id'],owner(request))
    @router.get('/api/shops/{slug}/orders/{id}/pay')
    def pay(slug:str,id:str,request:Request):
        o=order(slug,id,request)
        if o['status']!='payment_pending' or not o.get('payment',{}).get('checkout_url'):raise HTTPException(409,'Geen open betaalpagina / No open checkout')
        # Adapter-validated HTTPS PSP URL only, never a browser supplied redirect.
        return RedirectResponse(o['payment']['checkout_url'],status_code=303,headers={'Cache-Control':'no-store','Referrer-Policy':'no-referrer'})
    app.include_router(router)
