const savedTheme = localStorage.getItem('artiport-theme');
document.documentElement.dataset.theme = ['light', 'dark'].includes(savedTheme) ? savedTheme : 'system';
