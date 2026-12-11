// Iterated destroy-and-repair search using the project's own reroute solver.
// Keep that original translation unit unmodified. Its CLI is not used here.
#define main reroute_original_main
#include "../reroute/reroute.cpp"
#undef main

struct Search : Solver {
    using Solver::Solver;
    I bestCost = numeric_limits<I>::max();
    map<Path,int> best;
    int bestCycle = -1, uphillShakes = 0, downhillRepairs = 0, restores = 0;

    // Recompute objective, per-request shipments, edge and transit loads from
    // only the paths. No floating tolerances and no use of change()/legs().
    void check() const {
        vector<int> sent(n*n), l(n*n), tr(n), df(n*n);
        I cost=0;
        for (auto [p,q]:flow) {
            if(q<=0 || p[1]<-1 || p[2]<-1 || (p[1]==-1 && p[2]!=-1))
                throw runtime_error("invalid path or volume");
            int a[4],m=0; a[m++]=p[0]; if(p[1]>=0)a[m++]=p[1]; if(p[2]>=0)a[m++]=p[2]; a[m++]=p[3];
            for(int i=0;i<m;i++){
                int v=a[i]; if(v<0 || v>=n)throw runtime_error("invalid office");
                for(int j=0;j<i;j++)if(v==a[j])throw runtime_error("cyclic route");
                if(i>0){int e=a[i-1]*n+v; if(price[e]<=0)throw runtime_error("missing leg"); l[e]+=q;}
                if(i>0 && i<m-1){tr[v]+=q; cost+=I(q)*hubFee[v];}
            }
            int od=a[0]*n+a[m-1]; sent[od]+=q; if(m==2)df[od]+=q;
        }
        if(sent!=demand || tr!=transit || l!=load || df!=directFlow || !log.empty())
            throw runtime_error("shipment or load accounting failed");
        for(int h=0;h<n;h++)if(tr[h]>cap[h])throw runtime_error("warehouse limit exceeded");
        for(int e=0;e<n*n;e++)cost+=I(100)*price[e]*((l[e]+4999)/5000);
        if(cost!=obj)throw runtime_error("objective mismatch");
    }
    void record(int cycle){
        if(obj<bestCost){check();best=flow;bestCost=obj;bestCycle=cycle;}
    }
    void restore(){
        if(flow!=best){
            while(!flow.empty()){auto [p,q]=*flow.begin(); change(p,-q);}
            for(auto [p,q]:best)change(p,q);
            ++restores;
        }
        if(obj!=bestCost)throw runtime_error("best restore failed");
        check();
    }

    void construct(){
        // A small seed-dependent change to the marginal transit price and
        // to the order in which hubs fill. Actual costs and caps never vary.
        lambda *= .83+.34*noise();
        for(int e=0;e<n*n;e++)refreshEdge(e);
        for(int h=0;h<n;h++)refreshHub(h);
        vector<pair<double,int>> z;
        for(int e=0;e<n*n;e++)if(load[e]>0)
            z.emplace_back(-price[e]/double(tail(load[e]))*(.87+.26*noise()),e);
        sort(z.begin(),z.end());
        for(auto item:z)if(load[item.second]>0)cut(item.second,false);
        trim();record(-1);
        sweep(1);record(-1);
    }

    vector<int> expensive(int k){
        vector<pair<double,int>> z;
        for(int e=0;e<n*n;e++)if(load[e]>0 && directFlow[e]>0){
            double v=price[e]/double(tail(load[e]));
            if(directFlow[e]<tail(load[e]))v*=.55;
            z.emplace_back(-v*(.65+.70*noise()),e);
        }
        k=min(k,int(z.size())); partial_sort(z.begin(),z.begin()+k,z.end());
        vector<int> a; for(int i=0;i<k;i++)a.push_back(z[i].second);
        return a;
    }
    // Ruin less valuable shortcuts at h (including some which cost a new
    // bypass truck); unlike trim(), this is intentionally not an improvement test.
    void evict(int h, int want){
        vector<pair<double,Path>> z;
        for(const auto& p:through[h]){auto sc=shortcut(p,h);int q=flow.at(p);
            z.emplace_back(double(bypassCost(sc,q))/q + lambda*(.55*noise()),p);
        }
        sort(z.begin(),z.end());
        for(auto const& [rank,p]:z){
            if(want<=0)break;
            int have=flow.at(p), remove=min(want,have); auto sc=shortcut(p,h);
            // Avoid an expensive *partial* shortcut when a whole path can
            // empty a truck and release substantially more space for less cash.
            if(remove<have && bypassCost(sc,have)<bypassCost(sc,remove))remove=have;
            change(p,-remove);change(sc.p,remove);want-=remove;
        }
    }
    void hubRuin(){
        vector<pair<double,int>> hs;
        for(int h=0;h<n;h++)if(transit[h]>0){double u=double(transit[h])/cap[h];
            hs.emplace_back(-u*u*(.40+.90*noise()),h);
        }
        int k=min(int(hs.size()),max(1,n/22)); partial_sort(hs.begin(),hs.begin()+k,hs.end());
        for(int i=0;i<k;i++){int h=hs[i].second;
            evict(h,max(1,int(transit[h]*(.23+.26*noise()))));
        }
    }
    // Open a shared two-spoke corridor for several expensive last trucks
    // with the same endpoint. The first new spoke truck, or making room at
    // h, may outweigh these savings *at this instant*. That's allowed.
    void corridorRuin(int cycle){
        auto ranks=expensive(max(10,3*n)); if(ranks.empty())return;
        int lead=ranks[min(int(ranks.size())-1,int(min(24,int(ranks.size()))*noise()))];
        bool out=cycle%4==1; int anchor=out?lead/n:lead%n;
        vector<int> ed;
        for(int j=0;j<n;j++)if(j!=anchor){int e=out?edge(anchor,j):edge(j,anchor);
            if(load[e]>0 && directFlow[e]>=tail(load[e]))ed.push_back(e);
        }
        if(ed.empty()){hubRuin();return;}
        vector<pair<double,int>> cand;
        for(int e:ed)cand.emplace_back(-price[e]/double(tail(load[e]))*(.75+.50*noise()),e);
        int k=min(int(cand.size()),max(6,n/7));partial_sort(cand.begin(),cand.begin()+k,cand.end());
        struct Move {double gain;int e,q;};
        vector<Move> chosen;int dest=-1,volume=0;double bestScore=-INF;
        for(int h=0;h<n;h++)if(h!=anchor && cap[h]>0){
            int remaining=cap[h]-transit[h], allowance=remaining+max(0,int(.42*transit[h]));
            vector<Move> options;
            for(int i=0;i<k;i++){int e=cand[i].second,a=e/n,b=e%n,q=tail(load[e]);
                if(a==h || b==h || q>allowance)continue;
                int other=out?edge(h,b):edge(a,h);
                I edgeGain=I(100)*price[e]-I(hubFee[h])*q-I(100)*price[other]*(q>spare[other]);
                options.push_back({double(edgeGain)/q,e,q});
            }
            sort(options.begin(),options.end(),[](auto a,auto b){return a.gain==b.gain?a.e<b.e:a.gain>b.gain;});
            vector<Move> prefix;int qsum=0; double profit=0; int shared=out?edge(anchor,h):edge(h,anchor);
            double variety=.14*lambda*noise();
            for(auto m:options){if(qsum+m.q>allowance)continue;
                prefix.push_back(m);qsum+=m.q;profit+=m.gain*m.q;
                double fixed=double(I(100)*price[shared])*(trips(load[shared]+qsum)-trips(load[shared]));
                double score=(profit-fixed-.32*lambda*max(0,qsum-remaining))/qsum+variety;
                // Prefer a two-edge or larger joint move over an easy single.
                if(prefix.size()==1)score-=.44*lambda;
                if(score>bestScore){bestScore=score;dest=h;chosen=prefix;volume=qsum;}
                if(prefix.size()==6)break;
            }
        }
        if(dest<0){hubRuin();return;}
        int free=cap[dest]-transit[dest]; if(free<volume)evict(dest,volume-free);
        for(const auto& m:chosen){int a=m.e/n,b=m.e%n;
            change(direct(a,b),-m.q);change({a,dest,-1,b},m.q);
        }
    }
    void iterate(int budget){
        construct();
        for(int c=0;c<budget;c++){
            // Never mutate best. Restart from it after a bad excursion or
            // every three rounds. Keep the RNG advancing across restarts.
            if(c%3==0 || obj>bestCost+bestCost/200)restore();
            record(c); I before=obj;
            if(c%2==0)hubRuin(); else corridorRuin(c);
            if(obj>before)++uphillShakes;
            check(); record(c);
            I ruined=obj; sweep(1); record(c);
            if(obj<ruined)++downhillRepairs;
        }
        restore();
    }
};

int main(int argc,char** argv){
    try{
        if(argc!=5){cerr<<"usage: shake INSTANCE_DIR OUT.csv SEED BUDGET\n";return 2;}
        int budget=stoi(argv[4]); if(budget<0)throw runtime_error("BUDGET must be nonnegative");
        uint64_t seed=stoull(argv[3]); Search s(argv[1],seed);I start=s.obj;
        s.iterate(budget);s.write(argv[2]);
        cout<<fixed<<setprecision(5)<<"{\"seed\":"<<seed<<",\"budget\":"<<budget<<",\"direct_cost\":"<<start/1e5
            <<",\"cost\":"<<s.bestCost/1e5<<",\"best_cycle\":"<<s.bestCycle<<",\"uphill_shakes\":"<<s.uphillShakes
            <<",\"downhill_repairs\":"<<s.downhillRepairs<<",\"restores\":"<<s.restores<<",\"rows\":"<<s.flow.size()<<"}\n";
        return 0;
    }catch(const exception& e){cerr<<e.what()<<'\n';return 1;}
}
