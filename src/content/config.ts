import { defineCollection, z } from 'astro:content';

const posts = defineCollection({
  type: 'content',
  schema: z.object({
    title: z.string(),
    description: z.string().optional().default(''),
    pubDate: z.coerce.date(),
    category: z.string().default('Life'),
    heroImage: z.string().optional(),
    source: z.enum(['original', 'wordpress', 'blogger', 'quora']).default('original'),
    draft: z.boolean().default(false),
  }),
});

export const collections = { posts };
