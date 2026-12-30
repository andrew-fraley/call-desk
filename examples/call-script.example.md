# Call script (example)

> Starter script. Copy it to your DOCS_DIR as the file named by `script:` in
> config/call-desk.yaml, then make it yours. Merge fields like {{business_name}} are filled
> per prospect; an empty one shows as [missing: …]. Each `##` section is a jump link.

Prospect: **{{business_name}}** · {{category}} · {{rating}} stars ({{review_count}} reviews)
Phone: {{phone}} · Website: {{website}} · Site score: {{sa_score}}/100

## Opener

Hi, this is {{my_name}}. Is this {{owner_name}}?

I build and look after websites for local businesses. I was looking at how people find
{{business_name}} online and noticed one thing worth a quick mention. Do you have
thirty seconds?

## Gatekeeper

Hi, this is {{my_name}}. I'm calling for the owner of {{business_name}}. It's about
something I noticed on your website. Is {{owner_name}} available, or is there a better
time to reach them?

- If they ask what it's about: "I looked at your website and found {{top_finding}}.
  Happy to send a short summary by email."

## Voicemail

Hi, this is {{my_name}}, calling for {{business_name}}. I looked at your website and
noticed {{top_finding}}. I've put a short summary together. I'll send it by email,
or you can reach me back on this number. Thanks.

## Owner

The main things I found:

1. {{top_finding}}
2. {{finding_2}}
3. {{finding_3}}

You show up at position {{best_position}} on Maps; on the regular search results
you're {{organic_rank}}.

Would it help if I sent this over in a short email?

## Not interested

No problem at all. Thanks for your time. Is it all right if I send the summary anyway,
in case it's useful later?

## Just send info

Happy to. What's the best email for you? I'll send a short summary of what I found,
nothing more.
