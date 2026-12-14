"""Check actual model answers for buyer/retailer confusion; no purchase."""
import asyncio
from fastmcp import Client

async def main():
    async with Client('http://127.0.0.1:8090/mcp',timeout=90) as client:
        for language,message in [('nl','Ik ben op zoek naar bedrijfskleding.'),('en','I am looking to buy workwear for our company.')]:
            session=(await client.call_tool('create_workspace',{})).data
            result=(await client.call_tool('clarify_requirements',{'session_id':session['id'],'message':message})).data
            reply=next(m['texts'][language] for m in reversed(result['history']) if m.get('role')=='assistant' and m.get('kind')=='text')
            lowered=reply.casefold()
            for phrase in ('ons assortiment','wij verkopen','our assortment','our product range','we sell','delta works richt zich op kantoormeubilair','nieuwe werkplekinrichting'):
                assert phrase not in lowered, (language,phrase)
            assert any(word in lowered for word in ('bedrijfskleding','werkkleding','workwear','clothing','garments')), reply
            assert '?' in reply, reply
            assert result['status']=='draft'
            print(language.upper()+': '+reply)
        print('Buyer-role checks passed in both languages; no purchase authorized.')

if __name__=='__main__':asyncio.run(main())
