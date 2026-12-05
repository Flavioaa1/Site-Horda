export interface NavLink {
  label: string;
  href: string;
}

export interface FeatureItem {
  title: string;
  description: string;
  tag: string;
  icon: 'bolt' | 'shield' | 'layers' | 'compass' | 'code' | 'globe';
}

export interface PillarItem {
  number: string;
  title: string;
  description: string;
}

export interface FaqItem {
  question: string;
  answer: string;
}

export const siteConfig = {
  name: 'Site Horda',
  shortName: 'HORDA',
  tagline: 'Arquitetura estática veloz e presença digital de alto impacto',
  description:
    'Site de teste profissional do projeto Site Horda construído com Astro, TypeScript, Tailwind CSS, SEO técnico completo e deploy na Cloudflare Pages.',
  url: 'https://horda.site-horda.workers.dev',
  locale: 'pt_BR',
  language: 'pt-BR',
  ogImage: '/og-image.svg',
  email: 'contato@horda.dev',
  githubUrl: 'https://github.com/Flavioaa1/Site-Horda',
} as const;

export const navLinks: NavLink[] = [
  { label: 'Recursos', href: '/#recursos' },
  { label: 'Sobre', href: '/#sobre' },
  { label: 'FAQ', href: '/#faq' },
  { label: 'Contato', href: '/#contato' },
];

export const heroData = {
  badge: 'Projeto Experimental • Astro + Cloudflare',
  titleStart: 'Força visual e',
  titleAccent: 'velocidade extrema',
  titleEnd: 'na web moderna.',
  subtitle:
    'Uma vitrine de testes construída com arquitetura estática em Astro, design escuro em carmesim e dourado, SEO técnico completo e distribuição global na borda.',
  primaryCta: {
    label: 'Começar agora',
    href: '#contato',
  },
  secondaryCta: {
    label: 'Explorar recursos',
    href: '#recursos',
  },
  metrics: [
    { value: '100% Estático', label: 'HTML pré-renderizado sem servidor pesado' },
    { value: 'SEO Técnico', label: 'Sitemap, robots.txt, Open Graph e JSON-LD' },
    { value: 'Edge Global', label: 'Cabeçalhos de segurança e cache imutável' },
  ],
} as const;

export const featuresData = {
  eyebrow: 'Recursos da Estrutura',
  title: 'Tudo o que um projeto moderno precisa desde o primeiro deploy',
  subtitle:
    'Cada módulo foi pensado para unir carregamento instantâneo, manutenção simples e boas práticas reais de produção.',
  items: [
    {
      title: 'Renderização Estática Ultrarrápida',
      description:
        'Páginas compiladas em HTML puro com zero JavaScript desnecessário no navegador, garantindo abertura imediata em qualquer conexão.',
      tag: 'Performance',
      icon: 'bolt',
    },
    {
      title: 'Identidade Visual Modular',
      description:
        'Paleta escura em obsidiana, vermelho carmesim e dourado com tokens organizados no Tailwind CSS para evoluir o tema sem retrabalho.',
      tag: 'Design System',
      icon: 'layers',
    },
    {
      title: 'SEO e Metadados Completos',
      description:
        'Tags canônicas, Open Graph, Twitter Cards, Schema.org em JSON-LD, sitemap XML automático e robots.txt configurados na raiz.',
      tag: 'Indexação',
      icon: 'compass',
    },
    {
      title: 'Cabeçalhos HTTP de Segurança',
      description:
        'Arquivo _headers pronto para Cloudflare Pages com proteção contra clickjacking, MIME sniffing e política de cache otimizada.',
      tag: 'Segurança',
      icon: 'shield',
    },
    {
      title: 'Conteúdo Centralizado em TypeScript',
      description:
        'Textos, links e perguntas frequentes vivem em um único arquivo tipado, permitindo editar todo o site sem mexer no layout.',
      tag: 'Manutenção',
      icon: 'code',
    },
    {
      title: 'Pronto para Edge Global',
      description:
        'Publicado diretamente na infraestrutura da Cloudflare Pages com HTTPS automático, compressão moderna e deploy contínuo via Git.',
      tag: 'Infraestrutura',
      icon: 'globe',
    },
  ] satisfies FeatureItem[],
} as const;

export const aboutData = {
  eyebrow: 'Sobre o Projeto',
  title: 'Um laboratório enxuto, elegante e pronto para crescer',
  paragraphs: [
    'O Site Horda nasceu como um ambiente de teste estruturado para validar fluxos completos de desenvolvimento moderno: da criação de componentes modulares ao deploy automatizado em nuvem.',
    'Em vez de depender de templates genéricos ou códigos engessados, esta base adota separação clara entre conteúdo, estilos, metadados de busca e camada de apresentação.',
  ],
  pillars: [
    {
      number: '01',
      title: 'Arquitetura Limpa',
      description:
        'Componentes independentes e semânticos que facilitam adicionar novas páginas, seções ou integrações futuras.',
    },
    {
      number: '02',
      title: 'Contraste e Legibilidade',
      description:
        'Hierarquia tipográfica clara em Space Grotesk e Inter, pensada para leitura confortável em desktop e celular.',
    },
    {
      number: '03',
      title: 'Publicação Descomplicada',
      description:
        'Build estático previsível, versionado no GitHub e servido com baixa latência em qualquer região.',
    },
  ] satisfies PillarItem[],
  stackSummaryTitle: 'Resumo técnico da versão atual',
  stackSpecs: [
    { label: 'Framework', value: 'Astro (Static Output)' },
    { label: 'Estilização', value: 'Tailwind CSS v4' },
    { label: 'Tipagem', value: 'TypeScript Strict' },
    { label: 'Hospedagem', value: 'Cloudflare Pages' },
    { label: 'Repositório', value: 'GitHub (branch main)' },
  ],
} as const;

export const faqData = {
  eyebrow: 'Perguntas Frequentes',
  title: 'Dúvidas comuns sobre esta base',
  subtitle: 'Respostas diretas sobre como editar, expandir e publicar o Site Horda.',
  items: [
    {
      question: 'Como altero os textos, títulos e links do site?',
      answer:
        'Todo o conteúdo principal está centralizado no arquivo src/data/site.ts. Basta editar as strings nesse arquivo e rodar um novo build para atualizar a página inicial, navegação e rodapé.',
    },
    {
      question: 'O formulário de contato já envia e-mails reais?',
      answer:
        'Nesta versão de teste estática, o formulário valida os campos no navegador e exibe uma confirmação interativa imediata. Quando quiser receber mensagens reais, basta conectar o endpoint a um Worker da Cloudflare, Formspree ou Resend.',
    },
    {
      question: 'Posso adicionar novas páginas além da inicial e da 404?',
      answer:
        'Sim. Crie qualquer arquivo .astro dentro de src/pages/ utilizando o componente BaseLayout.astro. O sitemap XML incluirá as novas rotas automaticamente no próximo build.',
    },
    {
      question: 'Por que usar saída estática em vez de servidor Node contínuo?',
      answer:
        'Arquivos estáticos eliminam manutenção de servidor, reduzem custos a zero no plano gratuito da Cloudflare Pages e oferecem carregamento quase instantâneo a partir do cache global.',
    },
    {
      question: 'Os cabeçalhos de segurança já vêm aplicados no deploy?',
      answer:
        'Sim. O arquivo public/_headers é copiado para dist/_headers durante a compilação e aplicado automaticamente pela Cloudflare Pages em todas as rotas publicadas.',
    },
    {
      question: 'Como atualizo o site depois de fazer alterações locais?',
      answer:
        'Após testar localmente, faça commit e push para a branch main no GitHub. Com o repositório conectado à Cloudflare Pages, cada push dispara uma nova publicação automática.',
    },
  ] satisfies FaqItem[],
} as const;

export const contactData = {
  eyebrow: 'Contato e Testes',
  title: 'Pronto para testar ou evoluir o projeto?',
  subtitle:
    'Use o formulário ao lado para validar a interação da interface ou acesse diretamente o repositório oficial para acompanhar o código-fonte.',
  channels: [
    {
      label: 'E-mail de referência',
      value: 'contato@horda.dev',
      href: 'mailto:contato@horda.dev',
    },
    {
      label: 'Código-fonte no GitHub',
      value: 'github.com/Flavioaa1/Site-Horda',
      href: 'https://github.com/Flavioaa1/Site-Horda',
    },
  ],
  form: {
    nameLabel: 'Seu nome',
    namePlaceholder: 'Ex.: Flávio Silva',
    emailLabel: 'Seu e-mail',
    emailPlaceholder: 'voce@exemplo.com',
    topicLabel: 'Objetivo do contato',
    topics: [
      'Feedback sobre o site de teste',
      'Sugestão de nova seção ou recurso',
      'Integração com API ou formulário real',
      'Outro assunto',
    ],
    messageLabel: 'Mensagem',
    messagePlaceholder: 'Escreva aqui sua observação ou teste de envio...',
    submitLabel: 'Enviar mensagem de teste',
    successTitle: 'Mensagem simulada com sucesso!',
    successDescription:
      'Os dados foram validados localmente nesta demonstração. Conecte um endpoint de formulário quando quiser enviar mensagens reais.',
  },
} as const;

export const footerData = {
  summary:
    'Base web moderna em Astro com identidade escura carmesim e dourado, preparada para entrega estática em borda.',
  statusLabel: 'Build estático ativo • Cloudflare Pages',
} as const;

export const notFoundData = {
  code: '404',
  title: 'Página não encontrada',
  description:
    'O endereço acessado não existe ou foi movido. Volte para a página inicial para continuar navegando pelo Site Horda.',
  ctaLabel: 'Voltar para o início',
} as const;
