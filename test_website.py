from unittest.mock import AsyncMock,Mock,patch
import asyncio
from cogs import website as w

async def run():
    cog=w.Website()
    i=Mock()
    i.response=AsyncMock()
    i.followup=AsyncMock()
    i.channel.send=AsyncMock(return_value=Mock(jump_url="https://discord.com/example"))
    with patch.object(w,'is_admin',return_value=False):
        await cog.setup_site.callback(cog,i)
        i.channel.send.assert_not_awaited()
    with patch.object(w,'is_admin',return_value=True):
        await cog.setup_site.callback(cog,i)
        i.channel.send.assert_awaited_once()
    args=i.channel.send.call_args.kwargs
    parts=args['view'].to_components()[0]['components']
    assert parts[0]['items'][0]['media']['url']=='attachment://'+args['files'][0].filename
    assert [b['url'] for row in parts[-2:] for b in row['components']]==[w.SITE+x for x in ['/','/#products','/profile','/profile#tickets']]
    print('OK setup_site, permissions, banner, links')
asyncio.run(run())
